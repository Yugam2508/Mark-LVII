"""
plugins/meal_planner.py — a recipe book, a meal plan for the week and the
groceries it needs.

    "Save a recipe: pasta bake, serves 4, 400 g pasta; 1 jar tomato sauce; 200 g cheese, vegetarian"
        action=add_recipe recipe="pasta bake" servings=4 ingredients="400 g pasta\n1 jar tomato sauce\n200 g cheese"
                          tags="vegetarian, high-carb" steps="Boil pasta. Mix. Bake 20 min."
    "How do I make the pasta bake?"                     action=show_recipe recipe="pasta bake"
    "What recipes do I have?" / "my quick recipes"      action=list_recipes (tags=quick)
    "Delete the chilli recipe"                          action=remove_recipe recipe=chilli
    "Pasta bake on Tuesday for dinner"                  action=plan recipe="pasta bake" day=Tuesday meal=dinner
    "Make it for 2 on Friday"                           action=plan recipe=... day=Friday servings=2
    "Clear Wednesday's dinner"                          action=unplan day=Wednesday meal=dinner
    "Plan my week"                                      action=plan_week
    "Plan my week, high-carb before Saturday's long run"
                                                        action=plan_week prefer=high-carb days="Friday"
    "Plan my week with some new recipe ideas"           action=plan_week suggest=true
    "What's on the menu this week?"                     action=week
    "What do I need to buy for this week's meals?"      action=groceries (start/end optional)
    "Put the ingredients on my shopping list"           action=to_shopping_list

plan_week only fills EMPTY slots (dinner by default) from today to six days
ahead; it never replaces a meal the user planned. Recipes with the preferred
tags win on the named days (or every day when no days are named), and a recipe
is not repeated in the week while others are left. `suggest=true` asks the
model for a few new recipes, adds them to the book tagged "suggested", and
falls back to the book when the model does not answer.

grocery_items(start, end) merges the ingredients of every planned meal in the
date range, scaled by planned servings / recipe servings, summing the same
ingredient in the same unit (g/kg and ml/l are normalised to g and ml).

Kept in "JARVIS Life/Meal Planner.json" beside the life profile.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Meal Planner.json"
EMPTY = {"recipes": [], "plan": []}
MEALS = ("breakfast", "lunch", "dinner", "snack")
MAX_SUGGEST = 5

_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_FRACTIONS = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3, "⅛": 0.125}
# unit spelling -> (canonical unit, factor to it)
_UNITS = {
    "g": ("g", 1), "gr": ("g", 1), "gram": ("g", 1), "grams": ("g", 1), "gramme": ("g", 1), "grammes": ("g", 1),
    "kg": ("g", 1000), "kgs": ("g", 1000), "kilo": ("g", 1000), "kilos": ("g", 1000),
    "kilogram": ("g", 1000), "kilograms": ("g", 1000),
    "mg": ("g", 0.001),
    "ml": ("ml", 1), "millilitre": ("ml", 1), "millilitres": ("ml", 1), "milliliter": ("ml", 1),
    "milliliters": ("ml", 1),
    "cl": ("ml", 10), "dl": ("ml", 100),
    "l": ("ml", 1000), "litre": ("ml", 1000), "litres": ("ml", 1000), "liter": ("ml", 1000),
    "liters": ("ml", 1000), "ltr": ("ml", 1000),
    "tbsp": ("tbsp", 1), "tbsps": ("tbsp", 1), "tablespoon": ("tbsp", 1), "tablespoons": ("tbsp", 1),
    "tsp": ("tsp", 1), "tsps": ("tsp", 1), "teaspoon": ("tsp", 1), "teaspoons": ("tsp", 1),
    "cup": ("cup", 1), "cups": ("cup", 1),
    "oz": ("g", 28.35), "lb": ("g", 453.6), "lbs": ("g", 453.6),
    "clove": ("clove", 1), "cloves": ("clove", 1),
    "tin": ("tin", 1), "tins": ("tin", 1), "can": ("tin", 1), "cans": ("tin", 1),
    "jar": ("jar", 1), "jars": ("jar", 1),
    "pack": ("pack", 1), "packs": ("pack", 1), "packet": ("pack", 1), "packets": ("pack", 1),
    "slice": ("slice", 1), "slices": ("slice", 1),
    "bunch": ("bunch", 1), "bunches": ("bunch", 1),
    "pinch": ("pinch", 1), "pinches": ("pinch", 1),
    "handful": ("handful", 1), "handfuls": ("handful", 1),
    "piece": ("", 1), "pieces": ("", 1), "pc": ("", 1), "pcs": ("", 1),
}


def _today() -> dt.date:
    return dt.date.today()


# ─────────────────────────────────────────────────────────────────────────────
#  Ingredients
# ─────────────────────────────────────────────────────────────────────────────
def _num(s: str) -> float | None:
    s = s.strip()
    for ch, v in _FRACTIONS.items():
        if ch in s:
            rest = s.replace(ch, "").strip()
            try:
                return (float(rest) if rest else 0) + v
            except ValueError:
                return None
    m = re.fullmatch(r"(\d+)\s+(\d+)/(\d+)", s)
    if m:
        return int(m.group(1)) + int(m.group(2)) / max(1, int(m.group(3)))
    m = re.fullmatch(r"(\d+)/(\d+)", s)
    if m:
        return int(m.group(1)) / max(1, int(m.group(2)))
    try:
        return float(s.replace(",", "."))
    except ValueError:
        return None


_QTY_RE = re.compile(r"^\s*(\d+\s+\d+/\d+|\d+/\d+|\d*[.,]?\d+\s*[½¼¾⅓⅔⅛]?|[½¼¾⅓⅔⅛])\s*(.*)$")


def _singular(word: str) -> str:
    w = word
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith(("oes", "ches", "shes", "sses")):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def item_key(name: str) -> str:
    """'Onions, chopped' -> 'onion'; used to merge the same ingredient."""
    s = str(name or "").lower().split(",")[0]
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"[^a-z0-9À-ɏ\s-]", " ", s)
    words = [w for w in s.split() if w not in ("of", "fresh", "a", "an", "the")]
    return " ".join(_singular(w) for w in words).strip()


def parse_ingredient(line: str) -> dict | None:
    """'200 g pasta' -> {"qty": 200.0, "unit": "g", "item": "pasta", "key": "pasta", "raw": ...}.
    Lines without a number keep qty None ('salt to taste')."""
    raw = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", str(line or "")).strip()
    if not raw:
        return None
    qty, unit, rest = None, "", raw
    m = _QTY_RE.match(raw)
    if m and m.group(1).strip():
        q = _num(m.group(1))
        if q is not None:
            qty, rest = q, m.group(2).strip()
            um = re.match(r"^([A-Za-z]+)\.?(?:\s+|$)(.*)$", rest)
            if um and um.group(1).lower() in _UNITS:
                canon, factor = _UNITS[um.group(1).lower()]
                unit, qty, rest = canon, qty * factor, um.group(2).strip()
    else:  # "a pinch of salt", "an onion"
        am = re.match(r"^(?:a|an|one)\s+([A-Za-z]+)\s*(.*)$", raw, re.I)
        if am:
            u = am.group(1).lower()
            if u in _UNITS:
                canon, factor = _UNITS[u]
                qty, unit, rest = 1.0 * factor, canon, am.group(2).strip()
            else:
                qty, rest = 1.0, (am.group(1) + " " + am.group(2)).strip()
    rest = re.sub(r"^of\s+", "", rest, flags=re.I).strip() or raw
    return {"qty": qty, "unit": unit, "item": rest, "key": item_key(rest) or rest.lower(), "raw": raw}


def _split_lines(text) -> list[str]:
    if isinstance(text, list):
        return [str(t).strip() for t in text if str(t).strip()]
    s = str(text or "").strip()
    if not s:
        return []
    if "\n" in s or ";" in s:
        parts = re.split(r"[\n;]+", s)
    else:  # "200 g pasta, 2 onions, salt" — split on commas only before a new quantity-ish word
        parts = re.split(r",\s*(?=\d|[½¼¾⅓⅔⅛]|a\s|an\s|some\s|salt|pepper|[A-Z])", s)
        if len(parts) == 1:
            parts = s.split(",")
    return [p.strip() for p in parts if p.strip()]


def _fmt_qty(qty: float | None, unit: str) -> str:
    if qty is None:
        return ""
    if unit == "g" and qty >= 1000:
        qty, unit = qty / 1000, "kg"
    elif unit == "ml" and qty >= 1000:
        qty, unit = qty / 1000, "l"
    if unit in ("g", "ml"):
        v = f"{round(qty):g}" if qty >= 10 else f"{round(qty, 1):g}"
    else:
        v = f"{round(qty, 2):g}"
    return f"{v} {unit}".strip() if unit else v


# ─────────────────────────────────────────────────────────────────────────────
#  Dates
# ─────────────────────────────────────────────────────────────────────────────
def parse_day(text, today: dt.date | None = None) -> dt.date | None:
    """'today', 'tomorrow', 'Tuesday' (the next one, today included), 'next Tuesday'
    (a week after this coming one), '2026-12-15', '15 December'."""
    today = today or _today()
    if isinstance(text, dt.date):
        return text
    s = str(text or "").strip().lower()
    if not s:
        return None
    if s in ("today", "tonight", "this evening"):
        return today
    if s in ("tomorrow", "tomorrow night"):
        return today + dt.timedelta(days=1)
    for i, name in enumerate(_DAYS):
        if re.search(rf"\b{name[:3]}(?:{name[3:]})?\b", s) or re.search(rf"\b{name[:3]}\b", s):
            ahead = (i - today.weekday()) % 7
            if s.startswith("next ") and ahead < 7:
                ahead += 7 if ahead else 7
            return today + dt.timedelta(days=ahead)
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        pass
    try:
        from plugins.renewals import parse_date
        return parse_date(s, today)
    except Exception:
        return None


def _as_date(v, default: dt.date) -> dt.date:
    d = parse_day(v) if v not in (None, "") else None
    return d or default


def _day_label(d: dt.date, today: dt.date | None = None) -> str:
    today = today or _today()
    n = (d - today).days
    name = d.strftime("%A")
    if n == 0:
        return f"Today ({name[:3]})"
    if n == 1:
        return f"Tomorrow ({name[:3]})"
    return f"{name} {d.day} {d.strftime('%b')}"


def _meal(text, default: str = "dinner") -> str:
    s = str(text or "").strip().lower()
    for m in MEALS:
        if s.startswith(m[:4]):
            return m
    if s in ("supper", "tea", "evening", "tonight"):
        return "dinner"
    if s in ("brunch", "midday", "noon"):
        return "lunch"
    return default


# ─────────────────────────────────────────────────────────────────────────────
#  Recipes
# ─────────────────────────────────────────────────────────────────────────────
def _norm_name(s: str) -> str:
    s = re.sub(r"[^a-z0-9\s]", " ", str(s or "").lower())
    words = [w for w in s.split() if w not in ("the", "my", "a", "an", "recipe", "some")]
    return " ".join(_singular(w) for w in words)


def match(name: str, recipes: list[dict]) -> tuple[dict | None, list[dict]]:
    """Forgiving: exact, normalised, substring, word overlap, then fuzzy."""
    q = _norm_name(name)
    if not q or not recipes:
        return None, []
    exact = [r for r in recipes if r["name"].lower() == str(name).strip().lower()]
    if exact:
        return exact[0], []
    norm = [r for r in recipes if _norm_name(r["name"]) == q]
    if len(norm) == 1:
        return norm[0], []
    inside = [r for r in recipes if q in _norm_name(r["name"]) or _norm_name(r["name"]) in q]
    if len(inside) == 1:
        return inside[0], []
    if inside:
        return None, inside
    qw = set(q.split())
    scored = []
    for r in recipes:
        rw = set(_norm_name(r["name"]).split())
        if rw and qw:
            overlap = len(qw & rw) / len(qw | rw)
            if overlap >= 0.5:
                scored.append((overlap, r))
    if scored:
        scored.sort(key=lambda x: -x[0])
        best = [r for s, r in scored if s == scored[0][0]]
        return (best[0], []) if len(best) == 1 else (None, best)
    names = {_norm_name(r["name"]): r for r in recipes}
    close = difflib.get_close_matches(q, list(names), n=3, cutoff=0.7)
    c = [names[n] for n in close]
    return (c[0], []) if len(c) == 1 else (None, c)


def _tags(text) -> list[str]:
    if isinstance(text, list):
        parts = text
    else:
        parts = re.split(r"[,;/]|\band\b", str(text or ""))
    out = []
    for t in parts:
        t = re.sub(r"\s+", "-", str(t).strip().lower()).strip("-#")
        if t and t not in out:
            out.append(t[:30])
    return out[:12]


def _tag_hit(recipe: dict, wanted: list[str]) -> int:
    have = set(recipe.get("tags") or [])
    hits = 0
    for w in wanted:
        if w in have or any(w.replace("-", "") == h.replace("-", "") for h in have):
            hits += 1
    return hits


def new_recipe(name: str, ingredients, servings=None, tags=None, steps="") -> dict:
    ings = [i for i in (parse_ingredient(x) for x in _split_lines(ingredients)) if i]
    try:
        sv = max(1, int(float(servings))) if servings not in (None, "") else 2
    except (TypeError, ValueError):
        sv = 2
    return {"id": uuid.uuid4().hex[:8], "name": name.strip()[:80], "servings": sv,
            "ingredients": ings, "tags": _tags(tags), "steps": str(steps or "").strip()[:4000],
            "added": _today().isoformat()}


def _recipe_text(r: dict) -> str:
    lines = [f"{r['name']} — serves {r.get('servings', 2)}"]
    if r.get("tags"):
        lines.append("Tags: " + ", ".join(r["tags"]))
    lines.append("")
    lines += ["• " + i["raw"] for i in r.get("ingredients") or []] or ["(no ingredients saved)"]
    if r.get("steps"):
        lines += ["", r["steps"]]
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
#  Plan
# ─────────────────────────────────────────────────────────────────────────────
def _slot(plan: list[dict], day: dt.date, meal: str) -> dict | None:
    iso = day.isoformat()
    return next((e for e in plan if e["date"] == iso and e["meal"] == meal), None)


def _set_slot(data: dict, day: dt.date, meal: str, recipe: dict, servings=None) -> dict:
    data["plan"] = [e for e in data["plan"] if not (e["date"] == day.isoformat() and e["meal"] == meal)]
    try:
        sv = max(1, int(float(servings))) if servings not in (None, "") else int(recipe.get("servings") or 2)
    except (TypeError, ValueError):
        sv = int(recipe.get("servings") or 2)
    e = {"date": day.isoformat(), "meal": meal, "recipe_id": recipe["id"], "name": recipe["name"], "servings": sv}
    data["plan"].append(e)
    data["plan"].sort(key=lambda x: (x["date"], MEALS.index(x["meal"]) if x["meal"] in MEALS else 9))
    return e


def _prune(data: dict, today: dt.date | None = None) -> bool:
    """Forget plan entries older than 60 days so the file stays small."""
    cut = ((today or _today()) - dt.timedelta(days=60)).isoformat()
    before = len(data["plan"])
    data["plan"] = [e for e in data["plan"] if e.get("date", "") >= cut]
    return len(data["plan"]) != before


def _week_text(data: dict, start: dt.date, end: dt.date, today: dt.date | None = None) -> str:
    lines = []
    d = start
    while d <= end:
        rows = [e for e in data["plan"] if e["date"] == d.isoformat()]
        rows.sort(key=lambda e: MEALS.index(e["meal"]) if e["meal"] in MEALS else 9)
        body = "; ".join(f"{e['meal']}: {e['name']}" + (f" (x{e['servings']})" if e.get("servings") else "")
                         for e in rows) or "—"
        lines.append(f"{_day_label(d, today)}: {body}")
        d += dt.timedelta(days=1)
    return "\n".join(lines)


def _day_set(text, start: dt.date, end: dt.date) -> set[str]:
    """Dates in [start, end] named in 'Friday, Saturday' / '2026-12-18'. Empty when none named."""
    out = set()
    for part in re.split(r"[,;&/]|\band\b", str(text or "")):
        part = part.strip()
        if not part:
            continue
        d = parse_day(part, start)
        if d and start <= d <= end:
            out.add(d.isoformat())
    return out


def choose_recipes(data: dict, start: dt.date, end: dt.date, meal: str = "dinner",
                   prefer=None, days=None) -> list[tuple[dt.date, dict]]:
    """Fill empty `meal` slots in [start, end] from the recipe book. Returns (day, recipe) picks
    without saving them."""
    recipes = data["recipes"]
    if not recipes:
        return []
    wanted = _tags(prefer)
    pref_days = _day_set(days, start, end)
    used: dict[str, int] = {}
    recent: dict[str, str] = {}
    for e in data["plan"]:
        recent[e["recipe_id"]] = max(recent.get(e["recipe_id"], ""), e["date"])
        if start.isoformat() <= e["date"] <= end.isoformat():
            used[e["recipe_id"]] = used.get(e["recipe_id"], 0) + 1
    picks = []
    d = start
    while d <= end:
        if not _slot(data["plan"], d, meal) and not any(p[0] == d for p in picks):
            apply_pref = bool(wanted) and (not pref_days or d.isoformat() in pref_days)

            def score(r, apply_pref=apply_pref):
                s = -3 * used.get(r["id"], 0)
                if apply_pref:
                    s += 5 * _tag_hit(r, wanted)
                elif wanted and pref_days and _tag_hit(r, wanted):
                    s -= 0  # neutral on other days
                if meal in (r.get("tags") or []):
                    s += 1
                return s

            best = sorted(recipes, key=lambda r: (-score(r), recent.get(r["id"], ""), r["name"].lower()))[0]
            picks.append((d, best))
            used[best["id"]] = used.get(best["id"], 0) + 1
            recent[best["id"]] = d.isoformat()
        d += dt.timedelta(days=1)
    return picks


def suggest_recipes(count: int, prefer=None, existing: list[str] | None = None) -> list[dict]:
    """New recipe ideas from the model; [] when it does not answer usefully."""
    try:
        from core import gemini
        n = max(1, min(MAX_SUGGEST, int(count or 3)))
        want = ", ".join(_tags(prefer))
        ask = (f"Suggest {n} simple home-cooked dinner recipes" + (f" that are {want}" if want else "") + ". "
               + (f"Avoid these, already known: {', '.join(existing[:30])}. " if existing else "")
               + 'Reply with JSON only: {"recipes": [{"name": str, "servings": int, "tags": [str], '
               '"ingredients": ["200 g pasta", ...], "steps": str}]}. Use metric units.')
        data = gemini.as_json(ask, tier=gemini.FAST, timeout_ms=10_000)
        if isinstance(data, list):
            data = {"recipes": data}
        if not isinstance(data, dict) or not isinstance(data.get("recipes"), list):
            return []
        out = []
        for r in data["recipes"][:n]:
            if not isinstance(r, dict) or not str(r.get("name") or "").strip():
                continue
            ings = r.get("ingredients") if isinstance(r.get("ingredients"), list) else []
            rec = new_recipe(str(r["name"]), [str(i) for i in ings], r.get("servings"),
                             list(r.get("tags") or []) + ["suggested"] if isinstance(r.get("tags"), list)
                             else ["suggested"], str(r.get("steps") or ""))
            if rec["ingredients"]:
                out.append(rec)
        return out
    except Exception as e:
        print(f"[meal_planner] suggestion failed: {e}")
        return []


# ─────────────────────────────────────────────────────────────────────────────
#  Groceries
# ─────────────────────────────────────────────────────────────────────────────
def _range_dates(start, end) -> tuple[dt.date, dt.date]:
    today = _today()
    s = start if isinstance(start, dt.date) else (parse_day(start) if start else None) or today
    e = end if isinstance(end, dt.date) else (parse_day(end, s) if end else None) or s + dt.timedelta(days=6)
    if e < s:
        s, e = e, s
    return s, e


def _merge(data: dict, start: dt.date, end: dt.date) -> list[dict]:
    by_id = {r["id"]: r for r in data["recipes"]}
    merged: dict[tuple[str, str], dict] = {}
    for e in data["plan"]:
        if not (start.isoformat() <= e["date"] <= end.isoformat()):
            continue
        r = by_id.get(e.get("recipe_id"))
        if not r:
            continue
        base = max(1, int(r.get("servings") or 1))
        scale = (int(e.get("servings") or base)) / base
        for ing in r.get("ingredients") or []:
            unit = ing.get("unit") or ""
            key = (ing.get("key") or item_key(ing.get("item", "")), unit if ing.get("qty") is not None else "?")
            row = merged.get(key)
            if row is None:
                row = merged[key] = {"item": ing.get("item") or key[0], "key": key[0], "qty": None,
                                     "unit": unit if ing.get("qty") is not None else "", "meals": []}
            if ing.get("qty") is not None:
                row["qty"] = (row["qty"] or 0) + float(ing["qty"]) * scale
            if r["name"] not in row["meals"]:
                row["meals"].append(r["name"])
    out = []
    for row in merged.values():
        q = _fmt_qty(row["qty"], row["unit"])
        row["text"] = f"{q} {row['item']}".strip() if q else row["item"]
        if row["qty"] is not None:
            row["qty"] = round(row["qty"], 2)
        out.append(row)
    out.sort(key=lambda r: r["key"])
    return out


def grocery_items(start=None, end=None) -> list[dict]:
    """Merged ingredients of every planned meal from `start` to `end` (inclusive; dates or
    'YYYY-MM-DD' / 'Friday'; default today .. today+6).

    Each item: {"item": "pasta", "key": "pasta", "qty": 600.0 | None, "unit": "g" | "ml" | "tin" | "" ,
                "text": "600 g pasta", "meals": ["pasta bake", ...]}.
    Quantities are scaled by planned servings / recipe servings; g/kg and ml/l are summed in g and ml
    ("text" shows kg / l from 1000 up). Never raises; [] on any problem."""
    try:
        s, e = _range_dates(start, end)
        with store.lock():
            data = store.load(FILE, EMPTY)
        return _merge(data, s, e)
    except Exception as ex:
        print(f"[meal_planner] grocery_items: {ex}")
        return []


# ─────────────────────────────────────────────────────────────────────────────
#  Briefing
# ─────────────────────────────────────────────────────────────────────────────
def briefing_lines(today: dt.date | None = None) -> list[str]:
    try:
        today = today or _today()
        data = store.load(FILE, EMPTY)
        rows = [e for e in data["plan"] if e.get("date") == today.isoformat()]
    except Exception:
        return []
    if not rows:
        return []
    rows.sort(key=lambda e: MEALS.index(e["meal"]) if e.get("meal") in MEALS else 9)
    dinner = [e for e in rows if e.get("meal") == "dinner"]
    if len(rows) == 1 and dinner:
        return [f"Tonight's dinner: {dinner[0]['name']}."]
    return ["Meals today: " + "; ".join(f"{e['meal']} {e['name']}" for e in rows) + "."]


# ─────────────────────────────────────────────────────────────────────────────
#  Tool
# ─────────────────────────────────────────────────────────────────────────────
PLUGIN = {
    "name": "meal_planner",
    "description": (
        "Recipe book and weekly meal plan. Use when the user saves a recipe (name, ingredients like "
        "'200 g pasta', servings, tags such as vegetarian/high-carb/quick, steps), asks how to make a saved "
        "recipe, plans a meal on a day ('pasta bake on Tuesday for dinner'), says 'plan my week' (fills empty "
        "dinners from the book, favouring tags they ask for, e.g. high-carb before long training days; "
        "suggest=true for new recipe ideas), asks what's on the menu this week, what groceries the planned "
        "meals need, or to put those ingredients on the shopping list. Actions: add_recipe, show_recipe, "
        "list_recipes, remove_recipe, plan, unplan, plan_week, week, groceries, to_shopping_list. "
        "For a plain shopping list not tied to meals, use the shopping_list tool."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description":
                       "add_recipe | show_recipe | list_recipes | remove_recipe | plan | unplan | plan_week | "
                       "week | groceries | to_shopping_list"},
            "recipe": {"type": "STRING", "description": "Recipe name, e.g. 'pasta bake'"},
            "ingredients": {"type": "STRING", "description":
                            "add_recipe: one ingredient per line (or ';'-separated), e.g. '200 g pasta; 2 onions'"},
            "servings": {"type": "INTEGER", "description": "Servings the recipe makes, or to cook when planning"},
            "tags": {"type": "STRING", "description": "Comma-separated tags: vegetarian, high-carb, quick, ..."},
            "steps": {"type": "STRING", "description": "add_recipe: method, optional"},
            "day": {"type": "STRING", "description": "plan/unplan: 'Tuesday', 'tomorrow', 'today' or YYYY-MM-DD"},
            "meal": {"type": "STRING", "description": "breakfast | lunch | dinner | snack (default dinner)"},
            "prefer": {"type": "STRING", "description": "plan_week: tags to favour, e.g. 'high-carb'"},
            "days": {"type": "STRING", "description":
                     "plan_week: days the preferred tags apply to, e.g. 'Friday, Saturday' (default every day)"},
            "suggest": {"type": "BOOLEAN", "description": "plan_week: also ask for new recipe ideas"},
            "start": {"type": "STRING", "description": "week/groceries/plan_week: first day (default today)"},
            "end": {"type": "STRING", "description": "week/groceries/plan_week: last day (default start + 6 days)"},
        },
        "required": ["action"],
    },
}

_ACTION_ALIASES = {
    "add": "add_recipe", "save": "add_recipe", "save_recipe": "add_recipe", "new_recipe": "add_recipe",
    "recipe": "show_recipe", "show": "show_recipe", "get_recipe": "show_recipe",
    "recipes": "list_recipes", "list": "list_recipes",
    "delete_recipe": "remove_recipe", "remove": "remove_recipe", "delete": "remove_recipe",
    "schedule": "plan", "plan_meal": "plan", "clear": "unplan", "unschedule": "unplan",
    "plan_my_week": "plan_week", "fill_week": "plan_week", "autoplan": "plan_week",
    "show_week": "week", "menu": "week", "plan_show": "week", "this_week": "week",
    "grocery": "groceries", "grocery_list": "groceries", "ingredients": "groceries",
    "shopping_list": "to_shopping_list", "add_to_shopping_list": "to_shopping_list",
}


def _which(name: str, recipes: list[dict], action: str) -> tuple[dict | None, str | None]:
    if not name:
        return None, outcome.ask(action, "Which recipe?")
    r, cands = match(name, recipes)
    if r:
        return r, None
    if cands:
        return None, outcome.ask(action, "Which one: " + ", ".join(c["name"] for c in cands[:6]) + "?")
    return None, outcome.failed(action, f"no recipe called '{name}' in the book",
                                recipes=", ".join(x["name"] for x in recipes[:15]) or None)


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = re.sub(r"[\s-]+", "_", str(p.get("action") or "").strip().lower())
    action = _ACTION_ALIASES.get(action, action)
    name = re.sub(r"\s+", " ", str(p.get("recipe") or "").strip())
    today = _today()
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            if _prune(data, today):
                store.save(FILE, data)
            recipes = data["recipes"]

            if action == "add_recipe":
                if not name:
                    return outcome.ask("add recipe", "What is the recipe called?")
                lines = _split_lines(p.get("ingredients"))
                old, _ = match(name, recipes)
                old = old if old and _norm_name(old["name"]) == _norm_name(name) else None
                if not lines and not old:
                    return outcome.ask("add recipe", f"What goes into {name}? List the ingredients with "
                                       "amounts, like '200 g pasta; 2 onions'.")
                rec = new_recipe(name, lines, p.get("servings"), p.get("tags"), p.get("steps") or "")
                if old:  # update in place, keep id so plans still point at it
                    if lines:
                        old["ingredients"] = rec["ingredients"]
                    if p.get("servings") not in (None, ""):
                        old["servings"] = rec["servings"]
                    if p.get("tags"):
                        old["tags"] = rec["tags"]
                    if p.get("steps"):
                        old["steps"] = rec["steps"]
                    rec = old
                else:
                    recipes.append(rec)
                store.save(FILE, data)
                unparsed = [i["raw"] for i in rec["ingredients"] if i["qty"] is None]
                return outcome.done("updated recipe" if old else "added recipe", recipe=rec["name"],
                                    servings=rec["servings"], ingredients=len(rec["ingredients"]),
                                    tags=", ".join(rec["tags"]) or None,
                                    without_amount=", ".join(unparsed[:8]) or None)

            if action == "list_recipes":
                wanted = _tags(p.get("tags"))
                rows = [r for r in recipes if not wanted or _tag_hit(r, wanted)]
                if not rows:
                    return outcome.done("listed recipes", count=0, tags=", ".join(wanted) or None,
                                        tip=None if recipes else "save one with action=add_recipe")
                rows.sort(key=lambda r: r["name"].lower())
                text = "\n".join(f"• {r['name']} (serves {r.get('servings', 2)})"
                                 + (f" — {', '.join(r['tags'])}" if r.get("tags") else "") for r in rows)
                store.show(player, "RECIPES", text)
                return outcome.done("listed recipes", count=len(rows), recipes=text)

            if action == "show_recipe":
                r, err = _which(name, recipes, "show recipe")
                if err:
                    return err
                text = _recipe_text(r)
                store.show(player, r["name"].upper(), text)
                return outcome.done("shown recipe", recipe=r["name"], details=text)

            if action == "remove_recipe":
                r, err = _which(name, recipes, "remove recipe")
                if err:
                    return err
                data["recipes"] = [x for x in recipes if x["id"] != r["id"]]
                before = len(data["plan"])
                data["plan"] = [e for e in data["plan"]
                                if not (e["recipe_id"] == r["id"] and e["date"] >= today.isoformat())]
                store.save(FILE, data)
                return outcome.done("removed recipe", recipe=r["name"],
                                    planned_meals_cleared=before - len(data["plan"]) or None)

            if action == "plan":
                r, err = _which(name, recipes, "plan meal")
                if err:
                    return err
                day = parse_day(p.get("day") or "today", today)
                if not day:
                    return outcome.ask("plan meal", f"Which day should {r['name']} be on?")
                if day < today:
                    return outcome.ask("plan meal", f"{day.isoformat()} has passed. Which day did you mean?")
                meal = _meal(p.get("meal"))
                prev = _slot(data["plan"], day, meal)
                e = _set_slot(data, day, meal, r, p.get("servings"))
                store.save(FILE, data)
                return outcome.done("planned meal", recipe=r["name"], day=_day_label(day, today),
                                    date=e["date"], meal=meal, servings=e["servings"],
                                    replaced=prev["name"] if prev and prev["name"] != r["name"] else None)

            if action == "unplan":
                day = parse_day(p.get("day"), today) if p.get("day") else None
                if not day:
                    return outcome.ask("unplan meal", "Which day should I clear?")
                meal = _meal(p.get("meal"), default="")
                gone = [e for e in data["plan"] if e["date"] == day.isoformat() and (not meal or e["meal"] == meal)]
                if not gone:
                    return outcome.failed("unplan meal", "nothing is planned then", day=_day_label(day, today),
                                          meal=meal or None)
                data["plan"] = [e for e in data["plan"] if e not in gone]
                store.save(FILE, data)
                return outcome.done("cleared", day=_day_label(day, today),
                                    meals=", ".join(f"{e['meal']} {e['name']}" for e in gone))

            if action in ("week", "plan_week", "groceries", "to_shopping_list"):
                start = _as_date(p.get("start"), today)
                if action in ("plan_week",) and start < today:
                    start = today
                end = _as_date(p.get("end"), start + dt.timedelta(days=6)) if p.get("end") \
                    else start + dt.timedelta(days=6)
                if end < start:
                    start, end = end, start
                if (end - start).days > 30:
                    end = start + dt.timedelta(days=30)

            if action == "week":
                rows = [e for e in data["plan"] if start.isoformat() <= e["date"] <= end.isoformat()]
                text = _week_text(data, start, end, today)
                store.show(player, "MEAL PLAN", text)
                return outcome.done("meal plan", start=start.isoformat(), end=end.isoformat(),
                                    planned=len(rows), plan=text)

            if action == "plan_week":
                meal = _meal(p.get("meal"))
                suggested, note = [], None
                if p.get("suggest") in (True, "true", "yes", 1, "1"):
                    empty = sum(1 for i in range((end - start).days + 1)
                                if not _slot(data["plan"], start + dt.timedelta(days=i), meal))
                    if empty:
                        suggested = suggest_recipes(min(MAX_SUGGEST, empty), p.get("prefer"),
                                                    [r["name"] for r in recipes])
                        if suggested:
                            known = {_norm_name(r["name"]) for r in recipes}
                            suggested = [s for s in suggested if _norm_name(s["name"]) not in known]
                            recipes.extend(suggested)
                        else:
                            note = "no new ideas came back from the model; used the recipe book"
                if not recipes:
                    return outcome.failed("plan week", "the recipe book is empty",
                                          tip="save a few recipes first (action=add_recipe), or ask for "
                                              "suggestions" if not p.get("suggest") else None,
                                          note=note)
                # Suggested recipes go first in the week so they actually get used.
                picks = choose_recipes(data, start, end, meal, p.get("prefer"), p.get("days"))
                if suggested:
                    sids = {s["id"] for s in suggested}
                    picked = {r["id"] for _, r in picks}
                    unused = [s for s in suggested if s["id"] not in picked]
                    for i, (d, r) in enumerate(picks):
                        if not unused:
                            break
                        if r["id"] not in sids and not _tag_hit(r, _tags(p.get("prefer"))):
                            picks[i] = (d, unused.pop(0))
                for d, r in picks:
                    _set_slot(data, d, meal, r)
                store.save(FILE, data)
                text = _week_text(data, start, end, today)
                store.show(player, "MEAL PLAN", text)
                if not picks:
                    return outcome.done("plan week", filled=0, reason=f"every {meal} is already planned",
                                        plan=text, note=note)
                return outcome.done("plan week", filled=len(picks), meal=meal,
                                    new_recipes=", ".join(s["name"] for s in suggested) or None,
                                    note=note, plan=text)

            if action in ("groceries", "to_shopping_list"):
                items = _merge(data, start, end)
                if not items:
                    return outcome.done("groceries", count=0, start=start.isoformat(), end=end.isoformat(),
                                        reason="no planned meals with ingredients in that range")
                text = "\n".join(f"• {i['text']}" for i in items)
                if action == "groceries":
                    store.show(player, "GROCERIES", text)
                    return outcome.done("groceries", count=len(items), start=start.isoformat(),
                                        end=end.isoformat(), items=text)
        # to_shopping_list: outside the lock, the other plugin has its own storage.
        if action == "to_shopping_list":
            try:
                from plugins import shopping_list
                add = getattr(shopping_list, "add_items")
            except (ImportError, AttributeError):
                return outcome.failed("to shopping list", "the shopping list isn't available",
                                      items=len(items))
            try:
                n = add([i["text"] for i in items], "meal planner")
            except Exception as e:
                return outcome.failed("to shopping list", f"the shopping list refused: {e}")
            try:
                n = int(n)
            except (TypeError, ValueError):
                return outcome.unverified("to shopping list", "the shopping list did not say what it added",
                                          sent=len(items))
            return outcome.done("added to shopping list", added=n, sent=len(items),
                                already_there=(len(items) - n) or None)

        return outcome.failed(action or "meal planner", "unknown action",
                              actions="add_recipe show_recipe list_recipes remove_recipe plan unplan "
                                      "plan_week week groceries to_shopping_list")
    except Exception as e:
        return outcome.failed(action or "meal planner", f"{type(e).__name__}: {e}")
