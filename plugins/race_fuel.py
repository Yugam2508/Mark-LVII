"""
plugins/race_fuel.py — fuelling and hydration plans for training and racing in the heat.

    "I weigh 72 kg, sweat about 1.2 litres an hour, salty sweater"
                                    action=profile weight_kg=72 sweat_rate=1.2 sodium_loss=high
    "My gut handles 70 grams an hour"
                                    action=profile gut_carbs=70
    "I use Maurten gel 100: 25 g carbs"
                                    action=product product="Maurten gel 100: 25 g carbs"
    "SIS electrolyte tab: 500 mg sodium"
                                    action=product product="SIS electrolyte tab: 500 mg sodium"
    "Stop using the SIS tabs"       action=remove_product product="SIS electrolyte tab"
    "Sweat test: 72.4 kg before, 71.2 after, drank 500 ml, 60 min run at 30 degrees"
                                    action=sweat_test weight_before=72.4 weight_after=71.2 fluid_ml=500
                                    minutes=60 sport=run temperature=30
    "How should I fuel a 3 hour ride?"
                                    action=session sport=bike minutes=180 intensity=moderate temperature=31
    "What's my fuelling plan for the 70.3?"
                                    action=race   (optional swim_minutes / bike_minutes / run_minutes)
    "How do I fuel today's workout?"
                                    action=today
    "How do I carb load?"           action=carb_load
    "What's my fuel profile?"       action=profile (no other values)

Everything is plain arithmetic on widely used sports-nutrition guidance (the
constants below), so it is the same every time and works offline. The profile
and product table live in "JARVIS Life/Race Fuel.json". The race and today's
session are read from plugins/race_plan.py when a plan is set. General
guidance, not medical advice.
"""
from __future__ import annotations

import datetime as dt
import math
import re

from core import outcome
from plugins import _life_store as store

FILE = "Race Fuel.json"
EMPTY = {"profile": {}, "products": [], "sweat_tests": []}

# ── guidance constants ────────────────────────────────────────────────────────
WATER_ONLY_MIN = 60            # under ~60 min: water only, no carbs needed
# carbs g/h by duration band and intensity (easy, moderate, hard)
CARBS_60_90 = (30, 45, 60)     # 60–90 min: ~30–60 g/h
CARBS_90_150 = (45, 60, 60)    # 90–150 min: ~60 g/h
CARBS_LONG = (60, 75, 90)      # > 2.5 h: 60–90 g/h (glucose+fructose), only as far as the gut is trained
LONG_MIN = 150
GUT_DEFAULT = 60               # g/h most untrained guts tolerate
GUT_STEP = 10                  # "train the gut": raise ~10 g/h every 1–2 weeks in long sessions
FLUID_REPLACE = 0.7            # drink ~60–80 % of sweat losses …
FLUID_REPLACE_HEAT = 0.8       # … the upper end in the heat
FLUID_CAP_L = 1.0              # ~1 L/h is about what the gut empties; more risks sloshing / hyponatraemia
HEAT_C = 28                    # above this the heat adjustments kick in
SWEAT_DEFAULT_L = 0.8          # unmeasured sweat rate at ~20 °C, moderate effort
SWEAT_PER_5C = 0.10            # sweat rate rises ~10 % per 5 °C warmer than measured
SWEAT_INTENSITY = {"easy": 0.8, "moderate": 1.0, "hard": 1.2}
SODIUM_MG_L = {"low": 300, "medium": 450, "high": 600}   # mg sodium per litre drunk (~300–600)
CAFFEINE_MG_KG = 3             # optional, ~3 mg/kg, for sessions of 90+ min / race
BREAKFAST_G_KG = (1, 4)        # pre-race breakfast 1–4 g/kg carbs, 2–4 h before
BREAKFAST_DEFAULT_G_KG = 2     # 2 g/kg about 3 h before is a common middle ground
CARB_LOAD_G_KG = (8, 10)       # 2–3 days before: 8–10 g/kg/day
BOTTLE_ML = 750                # a standard large bike bottle
RACE_TEMP_DEFAULT = 30         # the user races in Singapore heat
RUN_CARB_SHARE = 0.75          # running absorbs less: ~¾ of the bike rate
# 70.3 leg durations (min) by level when neither the user nor the plan gives them
LEGS_BY_LEVEL = {"beginner": (50, 210, 150), "intermediate": (40, 180, 125), "advanced": (32, 155, 105)}
DISCLAIMER = "general sports-nutrition guidance, not medical advice; test everything in training first"

_SPORTS = {"swim": r"swim", "bike": r"bike|ride|cycl|biking", "run": r"run|jog",
           "brick": r"brick"}


def _today() -> dt.date:
    return dt.date.today()


def _num(v) -> float:
    try:
        return float(re.sub(r"[^\d.,]", "", str(v)).replace(",", ".") or 0)
    except (TypeError, ValueError):
        return 0.0


def _r5(x: float) -> int:
    return int(round(x / 5.0)) * 5


def _fmt_min(m) -> str:
    h, mm = divmod(int(m), 60)
    return f"{h} h {mm:02d}" if h and mm else f"{h} h" if h else f"{mm} min"


def _sport(v) -> str:
    t = str(v or "").lower()
    for k, rx in _SPORTS.items():
        if re.search(rx, t):
            return k
    return ""


def _intensity(v) -> str:
    t = str(v or "").lower()
    if re.search(r"hard|race|threshold|interval|tempo|fast|vo2|z4|z5", t):
        return "hard"
    if re.search(r"easy|recovery|z1|z2|endurance|slow|technique|drill", t):
        return "easy"
    return "moderate"


def _bool(v) -> bool:
    if isinstance(v, bool):
        return v
    return str(v or "").strip().lower() in ("1", "true", "yes", "y", "on")


# ── products ──────────────────────────────────────────────────────────────────

def _kind(name: str) -> str:
    t = name.lower()
    for k, rx in (("tab", r"tab|electrolyte|salt|cap|nuun|hydration"), ("drink", r"drink|mix|powder|320|160|bottle"),
                  ("chew", r"chew|blok|bean|jell"), ("bar", r"bar\b|bar "), ("gel", r"gel|shot")):
        if re.search(rx, t):
            return k
    return "gel"


def parse_product(text: str) -> dict | None:
    """'Maurten gel 100: 25 g carbs' → {name, kind, carbs, sodium, caffeine}."""
    t = str(text or "").strip()
    if not t:
        return None
    name = re.split(r"[:=\-–]\s", t, maxsplit=1)[0].strip() if re.search(r"[:=\-–]\s", t) else \
        re.split(r"\s\d+(?:\.\d+)?\s*(?:g|mg)\b", t, maxsplit=1)[0].strip()
    rest = t[len(name):] if t.startswith(name) else t

    def grab(rx):
        m = re.search(rx, rest, re.I)
        return float(m.group(1)) if m else 0.0
    carbs = grab(r"(\d+(?:\.\d+)?)\s*g(?:rams?)?\s*(?:of\s*)?(?:carb|cho)")
    sodium = grab(r"(\d+(?:\.\d+)?)\s*mg\s*(?:of\s*)?(?:sodium|na\b)")
    caffeine = grab(r"(\d+(?:\.\d+)?)\s*mg\s*(?:of\s*)?caff")
    if not carbs and not sodium and not caffeine:
        carbs = grab(r"(\d+(?:\.\d+)?)\s*g\b")
    name = name[:60] or t[:60]
    return {"name": name, "kind": _kind(name), "carbs": carbs, "sodium": sodium, "caffeine": caffeine}


def _find(products: list[dict], kind: str, need: str) -> dict | None:
    """The product of this kind with the most of `need` (carbs/sodium/caffeine)."""
    c = [p for p in products if p.get("kind") == kind and p.get(need, 0) > 0]
    return max(c, key=lambda p: p[need]) if c else None


def _carb_item(products: list[dict]) -> dict | None:
    for k in ("gel", "chew", "bar"):
        p = _find(products, k, "carbs")
        if p:
            return p
    return None


# ── the numbers ───────────────────────────────────────────────────────────────

def sodium_mg_l(profile: dict) -> int:
    v = profile.get("sodium_loss")
    if isinstance(v, (int, float)) and v > 0:
        return int(min(1500, max(200, v)))
    return SODIUM_MG_L.get(str(v or "medium"), SODIUM_MG_L["medium"])


def sweat_rate(profile: dict, temp: float, intensity: str) -> tuple[float, bool]:
    """(L/h, measured?) scaled for temperature against where it was measured and for effort."""
    base = _num(profile.get("sweat_rate"))
    measured = base > 0
    ref = _num(profile.get("sweat_temp")) or 20.0 if measured else 20.0
    rate = base if measured else SWEAT_DEFAULT_L
    rate *= 1 + SWEAT_PER_5C * (temp - ref) / 5.0
    rate *= SWEAT_INTENSITY.get(intensity, 1.0) if not measured or intensity != "moderate" else 1.0
    return round(max(0.3, min(3.0, rate)), 2), measured


def plan_session(profile: dict, products: list[dict], sport: str, minutes: float, intensity: str = "moderate",
                 temp: float | None = None, caffeine: bool = False) -> dict:
    """carbs/h, fluid/h, sodium/h and a schedule for one session."""
    temp = float(temp if temp is not None else (profile.get("climate_temp") or RACE_TEMP_DEFAULT))
    hot = temp > HEAT_C
    gut = int(_num(profile.get("gut_carbs")) or GUT_DEFAULT)
    i = ("easy", "moderate", "hard").index(intensity) if intensity in ("easy", "moderate", "hard") else 1
    notes = []
    if minutes < WATER_ONLY_MIN:
        target = 0
    elif minutes <= 90:
        target = CARBS_60_90[i]
    elif minutes <= LONG_MIN:
        target = CARBS_90_150[i]
    else:
        target = CARBS_LONG[i]
    if sport == "swim":
        target = 0 if minutes < 90 else 30
    carbs = min(target, gut)
    if target > gut:
        notes.append(f"guidance is {target} g/h but your gut is trained to {gut} g/h: train the gut by adding "
                     f"~{GUT_STEP} g/h every 1–2 weeks in long sessions")
    rate, measured = sweat_rate(profile, temp, intensity)
    if sport == "swim":
        fluid_l = 0.0
    else:
        fluid_l = rate * (FLUID_REPLACE_HEAT if hot else FLUID_REPLACE)
        if minutes < WATER_ONLY_MIN and not hot:
            fluid_l = min(fluid_l, 0.5)
        if fluid_l > FLUID_CAP_L:
            notes.append(f"sweat ~{rate} L/h is more than you can absorb: cap ~{FLUID_CAP_L:g} L/h, "
                         "pre-load sodium and cool with ice/sponges")
        fluid_l = min(fluid_l, FLUID_CAP_L)
    fluid_ml = int(round(fluid_l * 1000 / 50.0) * 50)
    na_l = sodium_mg_l(profile)
    sodium = int(round(fluid_ml / 1000 * na_l / 10) * 10) if minutes >= WATER_ONLY_MIN or hot else 0
    if hot:
        notes.append(f"{temp:g} °C: fluid raised to ~{int(FLUID_REPLACE_HEAT * 100)} % of sweat; start "
                     "well hydrated, pre-cool (ice slushy) and weigh yourself before/after")
    if not measured and sport != "swim":
        notes.append("sweat rate estimated; a sweat test (action=sweat_test) makes fluid numbers yours")
    kg = _num(profile.get("weight_kg"))
    caf = 0
    if caffeine and minutes >= 90 and kg:
        caf = int(round(CAFFEINE_MG_KG * kg / 10) * 10)

    sched = []
    item = _carb_item(products)
    drink = _find(products, "drink", "carbs")
    tab = _find(products, "tab", "sodium")
    gels_h = 0.0
    if carbs:
        drink_carbs_h = 0.0
        if drink and fluid_ml and sport != "swim":
            bottles_h = fluid_ml / BOTTLE_ML
            drink_carbs_h = min(carbs, drink["carbs"] * bottles_h)
            sched.append(f"bottles: 1 serving {drink['name']} per {BOTTLE_ML} ml bottle "
                         f"(~{int(drink_carbs_h)} g carbs/h)")
        left = carbs - drink_carbs_h
        if left > 5:
            if item:
                gels_h = left / item["carbs"]
                every = max(10, _r5(60 / gels_h))
                sched.append(f"every {every} min: 1 {item['name']} ({item['carbs']:g} g carbs)")
            else:
                sched.append(f"every 20 min: ~{int(round(left / 3))} g carbs (gel, chews or drink mix)")
    if fluid_ml:
        sched.append(f"every 15 min: ~{_r5(fluid_ml / 4)} ml ({fluid_ml} ml/h)")
    if sodium:
        from_items = (gels_h * item["sodium"] if item else 0) + \
            ((fluid_ml / BOTTLE_ML) * drink["sodium"] if drink and carbs else 0)
        need = max(0, sodium - from_items)
        if tab and need > 50 and fluid_ml:
            per_bottle = need / (fluid_ml / BOTTLE_ML) / tab["sodium"]
            per_bottle = max(0.5, round(per_bottle * 2) / 2)
            sched.append(f"sodium: {per_bottle:g} {tab['name']} per {BOTTLE_ML} ml bottle "
                         f"(~{sodium} mg/h in all)")
        elif need > 50:
            sched.append(f"sodium: ~{int(need)} mg/h from electrolyte drink or salt caps")
    if caf:
        cp = _find(products, "gel", "caffeine")
        sched.append(f"optional caffeine: up to ~{caf} mg total ({CAFFEINE_MG_KG} mg/kg) in the second half"
                     + (f", e.g. {cp['name']} ({cp['caffeine']:g} mg)" if cp else ""))
    if sport == "swim":
        sched.append("swim: nothing during; eat 1–2 h before and drink after")
    elif not carbs:
        sched.append("under 60 min: water only" + (" with electrolytes in this heat" if hot else ""))
    hours = minutes / 60.0
    carry = {}
    if carbs and item and gels_h:
        carry[item["name"]] = math.ceil(gels_h * hours)
    if fluid_ml and sport == "bike":
        carry["bottles"] = math.ceil(fluid_ml * hours / BOTTLE_ML)
    return {"sport": sport, "minutes": int(minutes), "intensity": intensity, "temp": temp,
            "carbs_h": int(carbs), "fluid_ml_h": fluid_ml, "sodium_mg_h": sodium, "sweat_l_h": rate,
            "caffeine_mg": caf, "schedule": sched, "notes": notes, "carry": carry}


def _session_text(s: dict) -> str:
    head = f"{s['sport'].upper()} {_fmt_min(s['minutes'])} · {s['intensity']} · {s['temp']:g} °C"
    lines = [head, f"Carbs {s['carbs_h']} g/h · fluid {s['fluid_ml_h']} ml/h · sodium {s['sodium_mg_h']} mg/h",
             ""] + [f"• {x}" for x in s["schedule"]]
    if s["carry"]:
        lines += ["", "Carry: " + ", ".join(f"{v} × {k}" for k, v in s["carry"].items())]
    if s["notes"]:
        lines += ["", *[f"Note: {n}" for n in s["notes"]]]
    return "\n".join(lines)


def _session_facts(s: dict) -> dict:
    f = dict(sport=s["sport"], duration=_fmt_min(s["minutes"]), carbs_g_per_h=s["carbs_h"],
             fluid_ml_per_h=s["fluid_ml_h"], sodium_mg_per_h=s["sodium_mg_h"], schedule="; ".join(s["schedule"]))
    if s["carry"]:
        f["carry"] = ", ".join(f"{v} x {k}" for k, v in s["carry"].items())
    if s["notes"]:
        f["notes"] = "; ".join(s["notes"])
    return f


# ── race plan link ────────────────────────────────────────────────────────────

def _race_plan():
    """(data, weeks) from race_plan, or (None, []) when it is unavailable."""
    try:
        from plugins import race_plan
        data = store.load(race_plan.FILE, race_plan.EMPTY)
        return data, race_plan.build(data)
    except Exception as e:
        print(f"[race_fuel] race_plan unavailable: {e}")
        return None, []


def _todays_sessions(day: dt.date) -> list[dict] | None:
    try:
        from plugins import race_plan
        _data, weeks = _race_plan()
        if not weeks:
            return None
        return race_plan.today_sessions(weeks, day)
    except Exception:
        return None


def _parts(s: dict) -> list[tuple[str, int, str]]:
    """A plan session → [(sport, minutes, intensity)]; a brick is a ride then a run."""
    kind = str(s.get("kind") or "")
    inten = _intensity(f"{kind} {s.get('purpose', '')}")
    if kind == "long" and "race pace" not in str(s.get("purpose", "")):
        inten = "moderate"
    if s.get("sport") == "brick":
        return [("bike", int(s.get("bike") or 0), inten), ("run", int(s.get("run") or 0), inten)]
    return [(s.get("sport", ""), int(s.get("minutes") or 0), inten)]


def race_plan_fuel(profile: dict, products: list[dict], p: dict) -> dict:
    data, _weeks = _race_plan()
    race = (data or {}).get("race") or {}
    level = race.get("level") or "intermediate"
    dflt = LEGS_BY_LEVEL.get(level, LEGS_BY_LEVEL["intermediate"])
    legs = {k: int(_num(p.get(f"{k}_minutes"))) or dflt[i] for i, k in enumerate(("swim", "bike", "run"))}
    src = "given" if any(_num(p.get(f"{k}_minutes")) for k in legs) else f"estimated for {level} level"
    temp = _num(p.get("temperature")) or float(profile.get("climate_temp") or RACE_TEMP_DEFAULT)
    kg = _num(profile.get("weight_kg"))
    caffeine = _bool(p.get("caffeine")) if p.get("caffeine") is not None else True
    bike = plan_session(profile, products, "bike", max(legs["bike"], LONG_MIN + 1), "hard", temp, caffeine)
    bike["minutes"] = legs["bike"]
    run = plan_session(profile, products, "run", max(legs["run"], 91), "hard", temp, False)
    run["minutes"] = legs["run"]
    run_carbs = int(min(run["carbs_h"], round(bike["carbs_h"] * RUN_CARB_SHARE / 5) * 5))
    item = _carb_item(products)
    drink = _find(products, "drink", "carbs")
    bike_h, run_h = legs["bike"] / 60, legs["run"] / 60
    bottles = math.ceil(bike["fluid_ml_h"] * bike_h / BOTTLE_ML)
    drink_carbs = (drink["carbs"] * bottles) if drink else 0
    bike_gel_carbs = max(0, bike["carbs_h"] * bike_h - drink_carbs)
    gel_name = item["name"] if item else "gels (~25 g)"
    gel_g = item["carbs"] if item else 25
    bike_gels = math.ceil(bike_gel_carbs / gel_g)
    run_gels = math.ceil(run_carbs * run_h / gel_g)
    if kg:
        lo, hi = BREAKFAST_G_KG
        breakfast = (f"{int(BREAKFAST_DEFAULT_G_KG * kg)} g carbs ~3 h before the start "
                     f"(range {int(lo * kg)}–{int(hi * kg)} g = {lo}–{hi} g/kg, 2–4 h before), low fibre/fat")
    else:
        breakfast = "1–4 g carbs per kg body weight 2–4 h before the start (2 g/kg at ~3 h is typical), low fibre/fat"
    pre = "500 ml fluid with sodium 2 h before; 1 gel (~25 g) 15 min before the swim"
    caf = int(round(CAFFEINE_MG_KG * kg / 10) * 10) if (kg and caffeine) else 0
    run_fluid = run["fluid_ml_h"]
    return {
        "race": race.get("name") or "IRONMAN 70.3", "date": race.get("date") or "", "temp": temp,
        "legs": legs, "legs_source": src, "breakfast": breakfast, "pre_start": pre,
        "swim": "nothing during the swim",
        "bike": bike, "run": run, "run_carbs_h": run_carbs, "run_fluid_ml_h": run_fluid,
        "bike_bottles": bottles, "bike_gels": bike_gels, "run_gels": run_gels, "gel_name": gel_name,
        "drink": drink["name"] if drink else "", "caffeine_mg": caf,
        "total_carbs": int(bike["carbs_h"] * bike_h + run_carbs * run_h),
    }


def _race_text(r: dict) -> str:
    b, rn = r["bike"], r["run"]
    lines = [f"{r['race']}" + (f" — {r['date']}" if r["date"] else "") + f" · {r['temp']:g} °C",
             f"Legs ({r['legs_source']}): swim {_fmt_min(r['legs']['swim'])} · bike {_fmt_min(r['legs']['bike'])}"
             f" · run {_fmt_min(r['legs']['run'])}", "",
             f"BREAKFAST  {r['breakfast']}", f"PRE-START  {r['pre_start']}", f"SWIM       {r['swim']}",
             f"BIKE       {b['carbs_h']} g carbs/h · {b['fluid_ml_h']} ml/h · {b['sodium_mg_h']} mg sodium/h"]
    lines += [f"           • {x}" for x in b["schedule"]]
    lines += [f"RUN        {r['run_carbs_h']} g carbs/h · {r['run_fluid_ml_h']} ml/h at aid stations "
              f"(~150–250 ml each) · {rn['sodium_mg_h']} mg sodium/h, ice in cap/tri-suit",
              "", f"CARRY  bike: {r['bike_bottles']} bottles"
              + (f" of {r['drink']}" if r["drink"] else "") + f" + {r['bike_gels']} × {r['gel_name']}"
              f" · run: {r['run_gels']} × {r['gel_name']}",
              f"TOTAL  ~{r['total_carbs']} g carbs on course"]
    if r["caffeine_mg"]:
        lines.append(f"CAFFEINE optional ~{r['caffeine_mg']} mg ({CAFFEINE_MG_KG} mg/kg), late bike / run")
    notes = b["notes"]
    if notes:
        lines += ["", *[f"Note: {n}" for n in notes]]
    lines += ["", f"({DISCLAIMER})"]
    return "\n".join(lines)


# ── storage ───────────────────────────────────────────────────────────────────

def _load() -> dict:
    return store.load(FILE, EMPTY)


def _profile_facts(data: dict) -> dict:
    pr = data["profile"]
    return dict(weight_kg=pr.get("weight_kg") or "not set",
                sweat_rate_l_h=(f"{pr['sweat_rate']} (at {pr.get('sweat_temp', 20)} °C)" if pr.get("sweat_rate")
                                else "not set"),
                sodium=f"{sodium_mg_l(pr)} mg/L ({pr.get('sodium_loss') or 'medium, assumed'})",
                gut_carbs_g_h=pr.get("gut_carbs") or f"{GUT_DEFAULT} (assumed)",
                products="; ".join(_product_line(x) for x in data["products"]) or "none")


def _product_line(x: dict) -> str:
    bits = [f"{x[k]:g} {u}" for k, u in (("carbs", "g carbs"), ("sodium", "mg sodium"),
                                          ("caffeine", "mg caffeine")) if x.get(k)]
    return f"{x['name']} ({x['kind']}: {', '.join(bits) or 'no values'})"


def _set_profile(p: dict) -> tuple[dict, list[str]]:
    changed = []
    with store.lock():
        data = _load()
        pr = data["profile"]
        kg = _num(p.get("weight_kg"))
        if kg:
            if not 30 <= kg <= 200:
                raise ValueError("body weight should be in kg, between 30 and 200")
            pr["weight_kg"] = round(kg, 1)
            changed.append("weight")
        sr = _num(p.get("sweat_rate"))
        if sr:
            if sr > 10:           # given in ml/h
                sr /= 1000
            if not 0.2 <= sr <= 4:
                raise ValueError("sweat rate should be in litres per hour, between 0.2 and 4")
            pr["sweat_rate"] = round(sr, 2)
            pr["sweat_temp"] = _num(p.get("temperature")) or pr.get("sweat_temp") or 20
            changed.append("sweat rate")
        sl = str(p.get("sodium_loss") or "").lower().strip()
        if sl:
            m = re.search(r"\d+", sl)
            if m:
                pr["sodium_loss"] = int(m.group())
            elif re.search(r"high|salty|heavy|crust", sl):
                pr["sodium_loss"] = "high"
            elif re.search(r"low|light", sl):
                pr["sodium_loss"] = "low"
            else:
                pr["sodium_loss"] = "medium"
            changed.append("sodium loss")
        gut = _num(p.get("gut_carbs"))
        if gut:
            pr["gut_carbs"] = int(min(120, max(20, gut)))
            changed.append("gut-trained carbs")
        if p.get("product"):
            prod = parse_product(p.get("product"))
            if prod:
                _add_product(data, prod)
                changed.append(f"product {prod['name']}")
        if changed:
            store.save(FILE, data)
    return data, changed


def _add_product(data: dict, prod: dict) -> None:
    data["products"] = [x for x in data["products"] if x["name"].lower() != prod["name"].lower()] + [prod]


# ── briefing ──────────────────────────────────────────────────────────────────

def briefing_lines(today: dt.date | None = None) -> list[str]:
    """One line on days with a planned session of 90+ min, else nothing."""
    try:
        today = today or _today()
        todays = _todays_sessions(today)
        if not todays:
            return []
        long = [s for s in todays if s.get("sport") != "race" and int(s.get("minutes") or 0) >= 90]
        if not long:
            return []
        s = max(long, key=lambda x: x["minutes"])
        data = _load()
        sport, mins, inten = max(_parts(s), key=lambda x: x[1])
        f = plan_session(data["profile"], data["products"], sport, int(s["minutes"]), inten)
        carry = ", ".join(f"{v} × {k}" for k, v in f["carry"].items())
        line = (f"Fuel for today's {_fmt_min(s['minutes'])} {s['sport']}: ~{f['carbs_h']} g carbs/h, "
                f"{f['fluid_ml_h']} ml/h, {f['sodium_mg_h']} mg sodium/h" + (f" — pack {carry}" if carry else ""))
        return [line[:220]]
    except Exception as e:
        print(f"[race_fuel] briefing: {e}")
        return []


PLUGIN = {
    "name": "race_fuel",
    "description": (
        "Endurance fuelling and hydration planner for training and racing in the heat (IRONMAN 70.3). Use when "
        "the user gives their body weight, sweat rate, how salty they sweat, how many carbs per hour their gut "
        "handles, or the gels/drinks/electrolyte tabs they use (action=profile / product); reports a sweat test "
        "(weight before and after, fluid drunk, duration → action=sweat_test); asks how to fuel or hydrate a "
        "session (action=session), the race (action=race), today's planned workout (action=today), or how to "
        "carb load (action=carb_load). For the training plan itself use race_plan; to log a session use "
        "practice_log."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "profile | product | remove_product | sweat_test | session | race | today | "
                                      "carb_load"},
            "weight_kg": {"type": "NUMBER", "description": "Body weight in kg"},
            "sweat_rate": {"type": "NUMBER", "description": "Sweat rate in litres per hour"},
            "sodium_loss": {"type": "STRING", "description": "low | medium | high, or mg sodium per litre of sweat"},
            "gut_carbs": {"type": "NUMBER", "description": "Carbs per hour (g) the gut is trained to handle"},
            "product": {"type": "STRING",
                        "description": "A product with its values, e.g. 'Maurten gel 100: 25 g carbs' or "
                                       "'SIS electrolyte tab: 500 mg sodium' (for remove_product: its name)"},
            "weight_before": {"type": "NUMBER", "description": "For sweat_test: body weight kg before"},
            "weight_after": {"type": "NUMBER", "description": "For sweat_test: body weight kg after"},
            "fluid_ml": {"type": "NUMBER", "description": "For sweat_test: fluid drunk during, ml"},
            "sport": {"type": "STRING", "description": "swim | bike | run | brick"},
            "minutes": {"type": "NUMBER", "description": "Session duration in minutes"},
            "intensity": {"type": "STRING", "description": "easy | moderate | hard (race pace)"},
            "temperature": {"type": "NUMBER", "description": "Air temperature °C"},
            "caffeine": {"type": "BOOLEAN", "description": "Include optional caffeine (3 mg/kg)"},
            "swim_minutes": {"type": "NUMBER", "description": "For race: expected swim time, minutes"},
            "bike_minutes": {"type": "NUMBER", "description": "For race: expected bike time, minutes"},
            "run_minutes": {"type": "NUMBER", "description": "For race: expected run time, minutes"},
            "days": {"type": "INTEGER", "description": "For carb_load: 2 or 3 days"},
            "date": {"type": "STRING", "description": "For today: YYYY-MM-DD when not today"},
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "session").lower().strip().replace(" ", "_")
    try:
        if action in ("profile", "product", "add_product"):
            try:
                data, changed = _set_profile(p)
            except ValueError as e:
                return outcome.failed("fuel profile", str(e))
            if action != "profile" and not p.get("product"):
                return outcome.ask("add product", "Which product, and how many g carbs / mg sodium / mg "
                                                  "caffeine per serving?")
            facts = _profile_facts(data)
            store.show(player, "FUEL PROFILE", "\n".join(f"{k.replace('_', ' ')}: {v}" for k, v in facts.items()))
            return outcome.done("fuel profile " + ("updated" if changed else "shown"),
                                changed=", ".join(changed) or None, **facts)

        if action == "remove_product":
            name = str(p.get("product") or "").lower().strip()
            if not name:
                return outcome.ask("remove product", "Which product should I remove?")
            with store.lock():
                data = _load()
                keep = [x for x in data["products"] if name not in x["name"].lower()]
                gone = [x["name"] for x in data["products"] if x not in keep]
                if not gone:
                    return outcome.failed("remove product", f"no product matches '{name}'")
                data["products"] = keep
                store.save(FILE, data)
            return outcome.done("product removed", removed=", ".join(gone))

        if action == "sweat_test":
            before, after = _num(p.get("weight_before")), _num(p.get("weight_after"))
            mins, fluid = _num(p.get("minutes")), _num(p.get("fluid_ml"))
            if not (before and after and mins):
                return outcome.ask("sweat test", "I need your weight before and after (kg), how much you drank "
                                                 "(ml) and how long it lasted (minutes).")
            loss_l = before - after + fluid / 1000.0
            rate = loss_l / (mins / 60.0)
            if not 0.2 <= rate <= 4 or before < 30:
                return outcome.failed("sweat test", f"that gives {rate:.2f} L/h, which is not plausible; check "
                                                    "the weights are in kg and the fluid in ml")
            temp = _num(p.get("temperature")) or 20
            with store.lock():
                data = _load()
                data["sweat_tests"].append({"date": _today().isoformat(), "sport": _sport(p.get("sport")),
                                            "minutes": int(mins), "temp": temp, "loss_l": round(loss_l, 2),
                                            "rate_l_h": round(rate, 2), "intensity": _intensity(p.get("intensity"))})
                data["sweat_tests"] = data["sweat_tests"][-20:]
                data["profile"]["sweat_rate"] = round(rate, 2)
                data["profile"]["sweat_temp"] = temp
                if not data["profile"].get("weight_kg"):
                    data["profile"]["weight_kg"] = round(before, 1)
                store.save(FILE, data)
            pct = (before - after) / before * 100
            facts = dict(sweat_rate_l_h=round(rate, 2), temperature_c=temp, sweat_loss_l=round(loss_l, 2),
                         body_mass_change=f"-{pct:.1f} %",
                         replace_per_h=f"{int(min(FLUID_CAP_L, rate * FLUID_REPLACE) * 1000)}–"
                                       f"{int(min(FLUID_CAP_L, rate * FLUID_REPLACE_HEAT) * 1000)} ml",
                         tests_stored=len(data["sweat_tests"]))
            if pct > 2:
                facts["warning"] = "lost over 2 % body mass: drink more next time in sessions this long"
            return outcome.done("sweat test saved", **facts)

        data = _load()
        profile, products = data["profile"], data["products"]

        if action == "carb_load":
            kg = _num(p.get("weight_kg")) or _num(profile.get("weight_kg"))
            days = int(_num(p.get("days")) or 3)
            days = 2 if days < 3 else 3
            lo, hi = CARB_LOAD_G_KG
            rdata, _w = _race_plan()
            race = (rdata or {}).get("race") or {}
            facts = dict(days=days, per_kg=f"{lo}–{hi} g carbs per kg per day")
            if race.get("date"):
                try:
                    rd = dt.date.fromisoformat(race["date"])
                    facts["from"] = (rd - dt.timedelta(days=days)).isoformat()
                    facts["to"] = (rd - dt.timedelta(days=1)).isoformat()
                    facts["race"] = race.get("name")
                except ValueError:
                    pass
            if kg:
                facts["grams_per_day"] = f"{int(lo * kg)}–{int(hi * kg)} g"
                facts["per_meal"] = f"~{int(lo * kg / 5)}–{int(hi * kg / 5)} g over 5–6 meals/snacks"
            else:
                facts["missing"] = "body weight — tell me your kg for grams"
            facts["how"] = ("rice, pasta, bread, potatoes, juice, sports drink; cut fibre and fat, keep protein "
                            "moderate; expect ~1–2 kg water weight; biggest meal lunch the day before, nothing new")
            facts["disclaimer"] = DISCLAIMER
            return outcome.done("carb loading", **facts)

        if action == "race":
            r = race_plan_fuel(profile, products, p)
            store.show(player, "RACE FUEL PLAN · 70.3", _race_text(r))
            b = r["bike"]
            return outcome.done(
                "race fuel plan", race=r["race"], date=r["date"] or None, temperature_c=r["temp"],
                legs=f"swim {r['legs']['swim']} / bike {r['legs']['bike']} / run {r['legs']['run']} min "
                     f"({r['legs_source']})",
                breakfast=r["breakfast"], pre_start=r["pre_start"], swim=r["swim"],
                bike=f"{b['carbs_h']} g carbs/h, {b['fluid_ml_h']} ml/h, {b['sodium_mg_h']} mg sodium/h; "
                     + "; ".join(b["schedule"]),
                run=f"{r['run_carbs_h']} g carbs/h, {r['run_fluid_ml_h']} ml/h at aid stations, "
                    f"{r['run']['sodium_mg_h']} mg sodium/h",
                carry=f"bike {r['bike_bottles']} bottles + {r['bike_gels']} x {r['gel_name']}; run "
                      f"{r['run_gels']} x {r['gel_name']}",
                total_carbs_g=r["total_carbs"], caffeine_mg=r["caffeine_mg"] or None,
                notes="; ".join(b["notes"]) or None, disclaimer=DISCLAIMER)

        if action == "today":
            day = _today()
            try:
                day = dt.date.fromisoformat(str(p.get("date") or "")[:10]) if p.get("date") else day
            except ValueError:
                pass
            todays = _todays_sessions(day)
            if todays is None:
                return outcome.ask("today's fuelling", "I can't read today's workout from a training plan. "
                                                       "Which sport, and how long?")
            if not todays:
                return outcome.done("today's fuelling", date=day.isoformat(), workout="rest day",
                                    advice="normal meals, drink to thirst, no session fuel needed")
            if any(s.get("sport") == "race" for s in todays):
                return run({**p, "action": "race"}, player, session_memory)
            temp = _num(p.get("temperature")) or None
            plans = []
            for s in todays:
                for sport, mins, inten in _parts(s):
                    if mins > 0 and sport:
                        plans.append(plan_session(profile, products, sport, mins, inten, temp,
                                                  _bool(p.get("caffeine"))))
            if not plans:
                return outcome.done("today's fuelling", date=day.isoformat(), workout="nothing timed today")
            store.show(player, "TODAY'S FUEL", "\n\n".join(_session_text(x) for x in plans))
            facts = {"date": day.isoformat()}
            for n, x in enumerate(plans, 1):
                pre = "" if len(plans) == 1 else f"{n}_"
                facts[f"{pre}session"] = f"{x['sport']} {_fmt_min(x['minutes'])} ({x['intensity']})"
                facts[f"{pre}fuel"] = (f"{x['carbs_h']} g carbs/h, {x['fluid_ml_h']} ml/h, "
                                       f"{x['sodium_mg_h']} mg sodium/h; " + "; ".join(x["schedule"]))
                if x["carry"]:
                    facts[f"{pre}carry"] = ", ".join(f"{v} x {k}" for k, v in x["carry"].items())
            notes = sorted({n for x in plans for n in x["notes"]})
            if notes:
                facts["notes"] = "; ".join(notes)
            return outcome.done("today's fuelling", **facts)

        # session (default)
        sport = _sport(p.get("sport"))
        mins = _num(p.get("minutes"))
        if not sport or not mins:
            return outcome.ask("session fuelling", "Which sport, and how long is the session?")
        temp = _num(p.get("temperature")) or None
        if sport == "brick":
            ride = int(mins * 0.8)
            plans = [plan_session(profile, products, "bike", ride, _intensity(p.get("intensity")), temp,
                                  _bool(p.get("caffeine"))),
                     plan_session(profile, products, "run", mins - ride, _intensity(p.get("intensity")), temp)]
            plans[1]["carbs_h"] = plans[0]["carbs_h"] if mins >= WATER_ONLY_MIN else 0
        else:
            plans = [plan_session(profile, products, sport, mins, _intensity(p.get("intensity")), temp,
                                  _bool(p.get("caffeine")))]
        store.show(player, "SESSION FUEL", "\n\n".join(_session_text(x) for x in plans))
        if len(plans) == 1:
            return outcome.done("session fuel plan", **_session_facts(plans[0]))
        return outcome.done("session fuel plan", bike="; ".join(f"{k}={v}" for k, v in
                                                               _session_facts(plans[0]).items()),
                            run="; ".join(f"{k}={v}" for k, v in _session_facts(plans[1]).items()))
    except Exception as e:
        return outcome.failed(f"race fuel {action}", str(e))
