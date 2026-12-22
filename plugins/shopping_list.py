"""
plugins/shopping_list.py — shopping lists: groceries, hardware, Amazon, whatever.

    "Add milk, eggs and 2 litres of orange juice"   action=add items="milk, eggs and 2 litres of orange juice"
    "Put screws on the hardware list"                action=add items=screws list=hardware
    "Add a phone case to Amazon"                     action=add items="phone case" list=Amazon
    "Milk is a staple"                               action=staple items=milk
    "Bread isn't a staple any more"                  action=staple items=bread staple=false
    "Restock the staples"                            action=restock
    "What's on the shopping list?"                   action=show
    "Got the milk and the eggs"                      action=check items="milk, eggs"
    "Actually I still need eggs"                     action=uncheck items=eggs
    "Take bananas off the list"                      action=remove items=bananas
    "Clear what I've bought"                         action=clear_checked
    "Empty the hardware list"                        action=clear list=hardware confirm=true
    "Which lists do I have?"                         action=lists

Adding the same thing twice merges it: "tomato" and "tomatoes" are one item,
"500g flour" plus "1 kg flour" becomes 1.5 kg, "1 l milk" plus "500 ml milk"
becomes 1.5 l. Quantities in different units are kept side by side ("2 + 1
pack"). Grocery items are sorted into aisles (produce, dairy, bakery, meat &
fish, pantry, frozen, drinks, household, other) from a small keyword table, so
the list reads in the order you walk the shop. Ticked items stay at the bottom
until clear_checked.

A staple is something you always want in the house. restock puts every staple
back on its list unless it is already there and unticked.

Other plugins add to it through `add_items(["2 onions", "rice"], source="meal
planner")`. `text_for_phone("groceries")` gives a plain-text checklist.

Kept in "JARVIS Life/Shopping List.json" beside the life profile, so both PCs
and the phone's OneDrive see the same list.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Shopping List.json"
EMPTY = {"items": [], "staples": []}
DEFAULT_LIST = "groceries"
MAX_ITEMS = 500

AISLES = ("produce", "dairy", "bakery", "meat & fish", "pantry", "frozen", "drinks", "household", "other")

# Checked in this order: the first aisle with a matching word or phrase wins, so
# "frozen peas" is frozen, "orange juice" is drinks and "peanut butter" pantry.
_AISLE_WORDS = [
    ("frozen", "frozen ice cream ice lolly fish finger pizza chip fries sorbet"),
    ("household", "toilet paper toilet roll kitchen roll paper towel tissue detergent washing up liquid "
                  "dish soap dishwasher tablet bleach cleaner sponge bin bag foil cling film shampoo "
                  "conditioner toothpaste toothbrush soap deodorant razor battery light bulb nappy diaper "
                  "laundry fabric softener wipe hand wash bin liner"),
    ("drinks", "juice water sparkling soda cola coke lemonade beer wine cider coffee tea squash "
               "energy drink kombucha"),
    ("bakery", "bread loaf roll bagel croissant baguette bun pitta pita wrap tortilla muffin crumpet "
               "naan cake doughnut donut brioche sourdough"),
    ("pantry", "rice pasta spaghetti noodle flour sugar salt pepper oil olive oil vinegar sauce ketchup "
               "mayo mayonnaise mustard stock cube stock tin can bean lentil chickpea cereal oat "
               "porridge granola honey jam peanut butter nutella spice cumin paprika curry paste "
               "tomato paste passata coconut milk soy sauce biscuit cookie cracker crisp chip chocolate "
               "nut almond walnut cashew raisin tea bag baking powder yeast vanilla gravy tuna "
               "sardine soup quinoa couscous"),
    ("dairy", "milk butter cheese cheddar mozzarella parmesan feta yogurt yoghurt cream egg "
              "creme fraiche custard margarine halloumi paneer"),
    ("meat & fish", "chicken beef pork lamb mince steak bacon sausage ham turkey salami chorizo fish "
                    "salmon cod haddock prawn shrimp tuna steak duck meat"),
    ("produce", "apple banana orange lemon lime grape strawberry blueberry raspberry berry pear peach "
                "plum mango pineapple melon watermelon kiwi avocado tomato potato sweet potato onion "
                "garlic ginger carrot broccoli cauliflower spinach lettuce salad cucumber pepper "
                "courgette zucchini aubergine eggplant mushroom celery leek cabbage kale pea bean "
                "sprout herb basil coriander cilantro parsley mint chilli chili corn beetroot radish "
                "spring onion squash pumpkin rocket fruit veg vegetable"),
]


def _singular(w: str) -> str:
    if len(w) <= 3 or w.endswith(("ss", "us", "is")):
        return w
    if w.endswith("ies"):
        return w[:-3] + "y"
    if w.endswith("oes") or w.endswith(("ches", "shes", "xes", "sses")):
        return w[:-2]
    if w.endswith("ves") and w not in ("olives", "chives"):
        return w[:-3] + "f"
    if w.endswith("s"):
        return w[:-1]
    return w


_STOP = {"the", "a", "an", "some", "of", "my", "more", "few", "any"}


def key(name: str) -> str:
    """'Tomatoes' and 'the tomato' -> 'tomato'. Case and plural insensitive."""
    words = [w for w in re.findall(r"[a-z0-9&']+", str(name or "").lower()) if w not in _STOP]
    return " ".join(_singular(w) for w in words)




def _build_aisles():
    out = []
    # Two-word phrases first so "olive oil" or "ice cream" are not split.
    phrases = {"olive oil", "ice cream", "ice lolly", "fish finger", "toilet paper", "toilet roll",
               "kitchen roll", "paper towel", "washing up liquid", "dish soap", "dishwasher tablet",
               "bin bag", "bin liner", "cling film", "light bulb", "fabric softener", "hand wash",
               "energy drink", "stock cube", "peanut butter", "curry paste", "tomato paste",
               "coconut milk", "soy sauce", "tea bag", "baking powder", "creme fraiche",
               "sweet potato", "spring onion"}
    for aisle, words in _AISLE_WORDS:
        text = " " + words + " "
        found = set()
        for ph in phrases:
            if f" {ph} " in text:
                found.add(key(ph))
                text = text.replace(f" {ph} ", " ")
        found |= {key(w) for w in text.split() if w}
        alt = "|".join(re.escape(t) for t in sorted(found, key=len, reverse=True))
        out.append((aisle, re.compile(r"\b(?:" + alt + r")\b")))
    return out


_AISLE_RE = _build_aisles()


def aisle_for(name: str) -> str:
    k = key(name)
    for aisle, rx in _AISLE_RE:
        if rx.search(k):
            return aisle
    return "other"


# ── quantities ──────────────────────────────────────────────────────────────
_NUMWORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
             "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "half": 0.5, "a couple": 2,
             "a couple of": 2, "couple": 2, "a dozen": 12, "dozen": 12, "half a dozen": 6}

# unit spelling -> (canonical unit, factor to the canonical unit)
_UNITS = {
    "g": ("g", 1), "gr": ("g", 1), "gram": ("g", 1), "grams": ("g", 1), "grammes": ("g", 1),
    "kg": ("g", 1000), "kgs": ("g", 1000), "kilo": ("g", 1000), "kilos": ("g", 1000),
    "kilogram": ("g", 1000), "kilograms": ("g", 1000),
    "ml": ("ml", 1), "millilitre": ("ml", 1), "millilitres": ("ml", 1), "milliliter": ("ml", 1),
    "milliliters": ("ml", 1), "cl": ("ml", 10),
    "l": ("ml", 1000), "litre": ("ml", 1000), "litres": ("ml", 1000), "liter": ("ml", 1000),
    "liters": ("ml", 1000), "ltr": ("ml", 1000),
    "lb": ("lb", 1), "lbs": ("lb", 1), "pound": ("lb", 1), "pounds": ("lb", 1),
    "oz": ("oz", 1), "ounce": ("oz", 1), "ounces": ("oz", 1),
    "dozen": ("", 12), "x": ("", 1),
}
for _u in ("pack", "packet", "bottle", "can", "tin", "bag", "box", "jar", "bunch", "loaf", "tub",
           "carton", "punnet", "roll", "bar", "head", "piece", "pair", "set", "sheet", "tube", "box"):
    _canon = {"packet": "pack", "tin": "can"}.get(_u, _u)
    _UNITS[_u] = (_canon, 1)
    _UNITS[_u + ("es" if _u.endswith(("x", "ch")) else "s")] = (_canon, 1)
_UNITS["loaves"] = ("loaf", 1)

_NUM = r"(\d+(?:[.,]\d+)?|half a dozen|a couple of|a couple|couple|a dozen|dozen|an?|one|two|three|four|" \
       r"five|six|seven|eight|nine|ten|twelve|half)"
_UNIT = "|".join(sorted((re.escape(u) for u in _UNITS), key=len, reverse=True))
_LEAD = re.compile(rf"^{_NUM}\s*(?:({_UNIT})\b\.?)?\s*(?:of\s+)?(.+)$", re.I)
_TRAIL = re.compile(r"^(.+?)\s*(?:x\s*(\d+)|\((\d+)\)|×\s*(\d+))$", re.I)


def _num(tok: str) -> float:
    t = tok.lower().replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return float(_NUMWORDS.get(t, 1))


def parse_item(text: str) -> tuple[str, dict]:
    """'2 litres of milk' -> ('milk', {'ml': 2000}); 'eggs x12' -> ('eggs', {'': 12}); 'milk' -> ('milk', {})."""
    s = re.sub(r"\s+", " ", str(text or "")).strip(" .;:-")
    s = re.sub(r"^(?:some|more|a few|few|the)\s+", "", s, flags=re.I)
    qty: dict = {}
    m = _TRAIL.match(s)
    if m:
        n = next(g for g in m.groups()[1:] if g)
        return m.group(1).strip(), {"": float(n)}
    m = _LEAD.match(s)
    if m and m.group(3).strip():
        n, unit, rest = m.group(1), m.group(2), m.group(3).strip()
        # "a" alone before a plain word is just an article: "a melon" is 1 melon.
        canon, factor = _UNITS.get((unit or "").lower(), ("", 1))
        amount = _num(n) * factor
        if n.lower() in ("dozen", "a dozen") and not unit:
            canon = ""
        qty = {canon: amount}
        s = rest
    return s, qty


def _fmt_num(x: float) -> str:
    return f"{x:g}" if x != int(x) else str(int(x))


def fmt_qty(q: dict) -> str:
    parts = []
    for unit, n in sorted((q or {}).items()):
        if unit == "g":
            parts.append(f"{_fmt_num(n / 1000)} kg" if n >= 1000 else f"{_fmt_num(n)} g")
        elif unit == "ml":
            parts.append(f"{_fmt_num(n / 1000)} l" if n >= 1000 else f"{_fmt_num(n)} ml")
        elif unit:
            parts.append(f"{_fmt_num(n)} {unit}{'s' if n != 1 and not unit.endswith('s') else ''}")
        else:
            parts.append(_fmt_num(n))
    return " + ".join(parts)


def _merge_qty(a: dict, b: dict) -> dict:
    out = dict(a or {})
    for unit, n in (b or {}).items():
        out[unit] = round(out.get(unit, 0) + n, 3)
    return out


def split_items(text) -> list[str]:
    """'milk, eggs and 2 litres of juice' -> ['milk', 'eggs', '2 litres of juice']."""
    if isinstance(text, (list, tuple)):
        return [str(t).strip() for t in text if str(t).strip()]
    s = str(text or "")
    keep = {"mac and cheese": "mac&&cheese", "salt and vinegar": "salt&&vinegar",
            "fish and chips": "fish&&chips", "salt and pepper": "salt&&pepper"}
    for a, b in keep.items():
        s = re.sub(re.escape(a), b, s, flags=re.I)
    parts = re.split(r",|;|\n|\s+&\s+|\band\b|\bplus\b", s, flags=re.I)
    return [p.replace("&&", " and ").strip(" .") for p in parts if p.strip(" .")]


def _list_name(text) -> str:
    s = re.sub(r"\s+", " ", str(text or "").strip())
    s = re.sub(r"\s*(shopping\s*)?list$", "", s, flags=re.I).strip()
    if not s or s.lower() in ("shopping", "grocery", "groceries", "food", "supermarket", "default"):
        return DEFAULT_LIST
    return s


def _same_list(a: str, b: str) -> bool:
    return a.lower() == b.lower()


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="minutes")


def _label(it: dict) -> str:
    q = fmt_qty(it.get("qty"))
    return f"{q} {it['name']}" if q else it["name"]


def _trim(items: list[dict]) -> list[dict]:
    """At most MAX_ITEMS: drop the oldest ticked items first, then the oldest of the rest."""
    if len(items) <= MAX_ITEMS:
        return items
    order = sorted(items, key=lambda i: (not i.get("checked"), i.get("added", "")))
    drop = {id(i) for i in order[:len(items) - MAX_ITEMS]}
    return [i for i in items if id(i) not in drop]


def _add_one(data: dict, raw: str, list_name: str, source: str = "", staple: bool = False,
             aisle: str = "") -> tuple[str, dict] | None:
    """Add or merge one item. Returns ('added'|'merged', item) or None when the text was empty."""
    name, qty = parse_item(raw)
    k = key(name)
    if not k:
        return None
    items = data["items"]
    it = next((i for i in items if i["key"] == k and _same_list(i["list"], list_name)), None)
    if it:
        if it.get("checked"):
            # Bought already: this is a new need, not more of the old one.
            it.update(checked=False, qty=qty, added=_now())
            it.pop("checked_at", None)
        else:
            it["qty"] = _merge_qty(it.get("qty"), qty)
        status = "merged"
    else:
        it = {"id": uuid.uuid4().hex[:8], "name": name, "key": k, "qty": qty, "list": list_name,
              "aisle": "", "checked": False, "added": _now()}
        items.append(it)
        status = "added"
    if aisle and aisle.lower() in AISLES:
        it["aisle"] = aisle.lower()
    elif not it.get("aisle"):
        it["aisle"] = aisle_for(name) if list_name.lower() == DEFAULT_LIST else "other"
    if source:
        it["source"] = source
    if staple:
        _set_staple(data, it, True)
    data["items"] = _trim(items)
    return status, it


def _set_staple(data: dict, it: dict, on: bool) -> None:
    st = data.setdefault("staples", [])
    st[:] = [s for s in st if not (s["key"] == it["key"] and _same_list(s["list"], it["list"]))]
    if on:
        st.append({"name": it["name"], "key": it["key"], "list": it["list"], "qty": it.get("qty") or {}})
    it["staple"] = bool(on)


def match(q: str, items: list[dict]) -> list[dict]:
    k = key(q)
    if not k:
        return []
    exact = [i for i in items if i["key"] == k]
    if exact:
        return exact
    qs = set(k.split())
    inside = [i for i in items if qs <= set(i["key"].split())]
    if inside:
        return inside
    close = difflib.get_close_matches(k, [i["key"] for i in items], n=3, cutoff=0.75)
    return [i for i in items if i["key"] in close]


def add_items(items: list[str], source: str = "", list_name: str = DEFAULT_LIST) -> int:
    """For other plugins (the meal planner): add these, merging duplicates. Returns how many were added
    or merged. Never raises; returns 0 when nothing could be saved."""
    try:
        if isinstance(items, str):
            items = split_items(items)
        lname = _list_name(list_name)
        n = 0
        with store.lock():
            data = store.load(FILE, EMPTY)
            for raw in items or []:
                if _add_one(data, str(raw), lname, source=str(source or "")):
                    n += 1
            if n:
                store.save(FILE, data)
        return n
    except Exception as e:
        print(f"[shopping_list] add_items failed: {type(e).__name__}: {e}")
        return 0


def from_phone(changes) -> int:
    """What the phone added or took off while it was on its own (core/phone_brain.py):
    [{"op": "add" | "off", "list", "items": [text]}]. The same change may arrive twice, so an item that is
    still to buy is not added again, and one that is gone already is no error. "off" ticks, it doesn't delete."""
    n = 0
    with store.lock():
        data = store.load(FILE, EMPTY)
        for c in (changes if isinstance(changes, list) else [])[:500]:
            if not isinstance(c, dict) or not isinstance(c.get("items"), list):
                continue
            lname = _list_name(c.get("list"))
            lname = next((i["list"] for i in data["items"] if _same_list(i["list"], lname)), lname)
            for raw in c["items"][:100]:
                k = key(parse_item(str(raw)[:80])[0])
                open_ = [i for i in data["items"] if i["key"] == k and _same_list(i["list"], lname) and not i.get("checked")]
                if c.get("op") == "add" and not open_ and _add_one(data, str(raw)[:80], lname, source="phone"):
                    n += 1
                elif c.get("op") == "off":
                    for i in open_:
                        i.update(checked=True, checked_at=_now())
                        n += 1
        if n:
            store.save(FILE, data)
    return n


def still_to_buy() -> dict[str, list[str]]:
    """{"groceries": ["2 l milk", "eggs"]} for the phone."""
    out: dict[str, list[str]] = {}
    for i in store.load(FILE, EMPTY)["items"]:
        if not i.get("checked"):
            out.setdefault(i["list"], []).append(_label(i))
    return out


def render(items: list[dict], list_name: str, phone: bool = False) -> str:
    rows = [i for i in items if _same_list(i["list"], list_name)]
    if not rows:
        return ""
    grouped = list_name.lower() == DEFAULT_LIST
    open_ = [i for i in rows if not i.get("checked")]
    done = [i for i in rows if i.get("checked")]
    box = ("[ ] ", "[x] ") if phone else ("☐ ", "☑ ")
    out = []
    if grouped:
        for aisle in AISLES:
            these = [i for i in open_ if (i.get("aisle") or "other") == aisle]
            if these:
                out.append(aisle.upper() if phone else aisle.capitalize())
                out += [box[0] + _label(i) + (" *" if i.get("staple") else "") for i in
                        sorted(these, key=lambda i: i["key"])]
    else:
        out += [box[0] + _label(i) for i in sorted(open_, key=lambda i: i.get("added", ""))]
    if done:
        out.append("Got:" if not phone else "GOT")
        out += [box[1] + _label(i) for i in done]
    return "\n".join(out)


def text_for_phone(list_name: str = DEFAULT_LIST) -> str:
    """A plain-text checklist for the phone. Never raises."""
    try:
        lname = _list_name(list_name)
        data = store.load(FILE, EMPTY)
        body = render(data["items"], lname, phone=True)
        return f"{lname.upper()} LIST\n\n" + (body or "(empty)")
    except Exception as e:
        return f"Shopping list unavailable: {e}"


def briefing_lines(today: dt.date | None = None) -> list[str]:
    """Quiet by design: one line only when a list has 10+ unticked items that have waited over 3 days."""
    try:
        today = today or dt.date.today()
        data = store.load(FILE, EMPTY)
        stale: dict[str, int] = {}
        for it in data["items"]:
            if it.get("checked"):
                continue
            try:
                age = (today - dt.date.fromisoformat(str(it.get("added", ""))[:10])).days
            except ValueError:
                continue
            if age > 3:
                stale[it["list"]] = stale.get(it["list"], 0) + 1
        big = [(n, c) for n, c in stale.items() if c >= 10]
        if not big:
            return []
        name, count = max(big, key=lambda x: x[1])
        return [f"Shopping: {count} items on the {name} list have been waiting more than 3 days."]
    except Exception:
        return []


PLUGIN = {
    "name": "shopping_list",
    "description": (
        "Shopping lists (default 'groceries'; others like 'hardware' or 'Amazon'). Use when the user wants "
        "something added to or taken off the shopping list, asks what's on it, says they got/bought something "
        "('got the milk'), wants bought items cleared, marks something as a staple they always need, or asks "
        "to restock staples. Actions: add (items as one comma/'and' separated string, quantities allowed "
        "like '2 litres milk'), show, check, uncheck, remove, clear_checked, clear (needs confirm=true), "
        "staple (staple=false to unmark), restock, lists. Not for to-do tasks or reminders."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "add | show | check | uncheck | remove | clear_checked | "
                                                        "clear | staple | restock | lists"},
            "items": {"type": "STRING", "description": "One or more items, comma or 'and' separated, e.g. "
                                                       "'milk, 500g flour and 2 onions'. 'all' to tick everything"},
            "list": {"type": "STRING", "description": "Which list: groceries (default), hardware, Amazon, ..."},
            "aisle": {"type": "STRING", "description": "Optional aisle override: produce, dairy, bakery, "
                                                       "meat & fish, pantry, frozen, drinks, household, other"},
            "staple": {"type": "BOOLEAN", "description": "add/staple: mark as a staple (false to unmark)"},
            "confirm": {"type": "BOOLEAN", "description": "clear: true once the user confirmed emptying the list"},
        },
        "required": ["action"],
    },
}


def _lists(data: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for it in data["items"]:
        out.setdefault(it["list"], []).append(it)
    return out


def _find(names: list[str], pool: list[dict]) -> tuple[list[dict], list[str], list[str]]:
    """(found items, names not found, ambiguity questions)."""
    found, missing, unsure = [], [], []
    for n in names:
        hits = match(n, pool)
        if not hits:
            missing.append(n)
        elif len(hits) == 1 or len({h["key"] for h in hits}) == 1:
            found.extend(h for h in hits if h not in found)
        else:
            unsure.append(f"'{n}' could be " + " or ".join(h["name"] for h in hits[:4]))
    return found, missing, unsure


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "show").strip().lower().replace(" ", "_")
    action = {"view": "show", "list": "show", "read": "show", "got": "check", "tick": "check",
              "bought": "check", "untick": "uncheck", "delete": "remove", "clear_bought": "clear_checked",
              "clear_done": "clear_checked", "add_staple": "staple", "show_lists": "lists"}.get(action, action)
    given_list = str(p.get("list") or "").strip()
    lname = _list_name(given_list)
    names = split_items(p.get("items"))
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            items = data["items"]
            # Use the stored spelling of a list name ("amazon" -> "Amazon").
            for existing in _lists(data):
                if _same_list(existing, lname):
                    lname = existing
                    break

            if action == "add":
                if not names:
                    return outcome.ask("add to list", "What should I add?")
                added, merged = [], []
                for raw in names:
                    r = _add_one(data, raw, lname, staple=bool(p.get("staple")), aisle=str(p.get("aisle") or ""))
                    if r:
                        (added if r[0] == "added" else merged).append(_label(r[1]))
                if not added and not merged:
                    return outcome.ask("add to list", "I didn't catch the items.")
                store.save(FILE, data)
                return outcome.done("added to list", list=lname, added=", ".join(added) or None,
                                    merged_with_existing=", ".join(merged) or None,
                                    staple=True if p.get("staple") else None)

            if action == "show":
                pool = [i for i in items if _same_list(i["list"], lname)]
                if not pool:
                    others = [n for n in _lists(data) if not _same_list(n, lname)]
                    return outcome.done("showed list", list=lname, count=0,
                                        other_lists=", ".join(others) or None)
                text = render(items, lname)
                store.show(player, f"{lname.upper()} LIST", text)
                open_n = sum(1 for i in pool if not i.get("checked"))
                return outcome.done("showed list", list=lname, to_buy=open_n, ticked=len(pool) - open_n,
                                    items=text)

            if action == "lists":
                ls = _lists(data)
                if not ls:
                    return outcome.done("listed lists", count=0)
                text = "; ".join(f"{n}: {sum(1 for i in v if not i.get('checked'))} to buy"
                                 for n, v in sorted(ls.items()))
                return outcome.done("listed lists", count=len(ls), lists=text)

            if action in ("check", "uncheck", "remove", "staple"):
                # check/uncheck/remove look in the named list, or every list when none was named.
                pool = [i for i in items if _same_list(i["list"], lname)] if given_list else list(items)
                if action == "check" and names and key(" ".join(names)) in ("all", "everything", "all of it"):
                    pool = [i for i in items if _same_list(i["list"], lname)]
                    for i in pool:
                        if not i.get("checked"):
                            i.update(checked=True, checked_at=_now())
                    store.save(FILE, data)
                    return outcome.done("ticked everything", list=lname, count=len(pool))
                if not names:
                    return outcome.ask(action, "Which items?")
                if action == "check":
                    # Prefer unticked items, so "got milk" never lands on last week's ticked milk.
                    open_pool = [i for i in pool if not i.get("checked")]
                    pool = open_pool or pool
                if action == "staple" and not pool:
                    pool = []
                found, missing, unsure = _find(names, pool)
                if unsure:
                    return outcome.ask(action, "Which one: " + "; ".join(unsure) + "?")
                if action == "staple":
                    on = p.get("staple") is not False and str(p.get("staple")).lower() != "false"
                    for n in missing:   # a staple need not be on the list right now
                        if on:
                            r = _add_one(data, n, lname, staple=True)
                            if r:
                                found.append(r[1])
                    if not on:
                        gone = [s for s in data.get("staples", []) if any(match(n, [s]) for n in missing)]
                        data["staples"] = [s for s in data.get("staples", []) if s not in gone]
                    for it in found:
                        _set_staple(data, it, on)
                    store.save(FILE, data)
                    return outcome.done("staples updated" if on else "staples removed",
                                        items=", ".join(i["name"] for i in found) or None,
                                        staple=on, staples_now=len(data.get("staples", [])))
                if not found:
                    return outcome.failed(action, "none of those are on the list", asked=", ".join(missing),
                                          list=lname if given_list else None)
                if action == "check":
                    for it in found:
                        it.update(checked=True, checked_at=_now())
                elif action == "uncheck":
                    for it in found:
                        it["checked"] = False
                        it.pop("checked_at", None)
                else:
                    ids = {it["id"] for it in found}
                    data["items"] = [i for i in items if i["id"] not in ids]
                store.save(FILE, data)
                verb = {"check": "ticked", "uncheck": "unticked", "remove": "removed"}[action]
                left = sum(1 for i in data["items"] if not i.get("checked")
                           and (not given_list or _same_list(i["list"], lname)))
                return outcome.done(verb, items=", ".join(i["name"] for i in found),
                                    not_on_list=", ".join(missing) or None, still_to_buy=left)

            if action == "clear_checked":
                before = len(items)
                data["items"] = [i for i in items if not (i.get("checked") and
                                 (not given_list or _same_list(i["list"], lname)))]
                n = before - len(data["items"])
                if n:
                    store.save(FILE, data)
                return outcome.done("cleared ticked items", count=n, list=lname if given_list else "all")

            if action == "clear":
                pool = [i for i in items if _same_list(i["list"], lname)]
                if not pool:
                    return outcome.done("cleared list", list=lname, count=0)
                if p.get("confirm") is not True and str(p.get("confirm")).lower() != "true":
                    return outcome.ask("clear list", f"Empty the whole {lname} list ({len(pool)} items)? "
                                       "Staples stay remembered.", list=lname, count=len(pool))
                data["items"] = [i for i in items if not _same_list(i["list"], lname)]
                store.save(FILE, data)
                return outcome.done("cleared list", list=lname, count=len(pool))

            if action == "restock":
                staples = [s for s in data.get("staples", [])
                           if not given_list or _same_list(s["list"], lname)]
                if not staples:
                    return outcome.done("restocked", count=0, note="no staples saved; say which items are staples")
                put = []
                for s in staples:
                    have = next((i for i in data["items"] if i["key"] == s["key"]
                                 and _same_list(i["list"], s["list"]) and not i.get("checked")), None)
                    if have:
                        have["staple"] = True
                        continue
                    q = fmt_qty(s.get("qty"))
                    r = _add_one(data, f"{q} {s['name']}" if q else s["name"], s["list"])
                    if r:
                        r[1]["staple"] = True
                        put.append(_label(r[1]))
                if put:
                    store.save(FILE, data)
                return outcome.done("restocked", count=len(put), added=", ".join(put) or None,
                                    already_on_list=len(staples) - len(put))

        return outcome.failed(action or "shopping list", "unknown action",
                              actions="add show check uncheck remove clear_checked clear staple restock lists")
    except Exception as e:
        return outcome.failed(action or "shopping list", f"{type(e).__name__}: {e}")
