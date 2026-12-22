"""
plugins/materials.py — properties of common materials, looked up instead of remembered.

    "How dense is titanium?"                         action=lookup material=titanium
    "Compare copper and aluminium"                   action=compare material="copper, aluminium"
    "Which materials conduct heat better than 200?"  action=rank property=thermal_conductivity min=200
    "How much does a 2 m steel bar grow by 30 °C?"   action=expansion material=steel length="2 m" delta_t=30

Typical room temperature values from standard reference tables, for solids in their usual
engineering form. Alloys, plastics and glasses vary by grade by 5 to 20 percent, so
a design with a safety margin that matters needs the supplier's data sheet.
"""
from __future__ import annotations

import difflib
import re

# key: (name to show, unit, factor from the table's number to SI)
PROPS = {
    "density": ("density", "kg/m³", 1),
    "youngs_modulus": ("Young's modulus", "GPa", 1e9),
    "thermal_conductivity": ("thermal conductivity", "W/(m·K)", 1),
    "specific_heat": ("specific heat", "J/(kg·K)", 1),
    "expansion": ("thermal expansion", "×10⁻⁶ /K", 1e-6),
    "melting_point": ("melting point", "°C", 1),
    "resistivity": ("electrical resistivity", "Ω·m", 1),
    "refractive_index": ("refractive index", "", 1),
    "band_gap": ("band gap", "eV", 1),
}
_KEYS = list(PROPS)
_ = None
# kind, then the columns in the order of PROPS. None = not meaningful, or varies too much to state.
TABLE: dict[str, tuple] = {
    "aluminium":        ("metal", 2700, 69, 237, 897, 23.1, 660.3, 2.65e-8, _, _),
    "aluminium 6061":   ("metal", 2700, 69, 167, 896, 23.6, 582, 3.99e-8, _, _),
    "brass":            ("metal", 8500, 105, 115, 380, 19, 930, 6.4e-8, _, _),
    "bronze":           ("metal", 8800, 110, 60, 380, 18, 950, 1.3e-7, _, _),
    "chromium":         ("metal", 7190, 279, 94, 449, 4.9, 1907, 1.25e-7, _, _),
    "copper":           ("metal", 8960, 120, 401, 385, 16.5, 1084.6, 1.68e-8, _, _),
    "gold":             ("metal", 19300, 79, 318, 129, 14.2, 1064.2, 2.21e-8, _, _),
    "invar":            ("metal", 8100, 141, 10.2, 515, 1.2, 1427, 8.2e-7, _, _),
    "iron":             ("metal", 7874, 211, 80, 449, 11.8, 1538, 9.7e-8, _, _),
    "lead":             ("metal", 11340, 16, 35, 129, 28.9, 327.5, 2.08e-7, _, _),
    "magnesium":        ("metal", 1738, 45, 156, 1023, 24.8, 650, 4.39e-8, _, _),
    "molybdenum":       ("metal", 10280, 329, 138, 251, 4.8, 2623, 5.34e-8, _, _),
    "nickel":           ("metal", 8908, 200, 91, 444, 13.4, 1455, 6.99e-8, _, _),
    "niobium":          ("metal", 8570, 105, 54, 265, 7.3, 2477, 1.52e-7, _, _),
    "platinum":         ("metal", 21450, 168, 72, 133, 8.8, 1768.3, 1.06e-7, _, _),
    "silver":           ("metal", 10490, 83, 429, 235, 18.9, 961.8, 1.59e-8, _, _),
    "carbon steel":     ("metal", 7850, 205, 50, 490, 11.7, 1480, 1.6e-7, _, _),
    "stainless steel 304": ("metal", 8000, 193, 16.2, 500, 17.3, 1425, 7.2e-7, _, _),
    "tantalum":         ("metal", 16690, 186, 57, 140, 6.3, 3017, 1.31e-7, _, _),
    "tin":              ("metal", 7287, 50, 67, 227, 22, 231.9, 1.15e-7, _, _),
    "titanium":         ("metal", 4506, 116, 21.9, 523, 8.6, 1668, 4.2e-7, _, _),
    "titanium ti-6al-4v": ("metal", 4430, 114, 6.7, 526, 8.6, 1630, 1.7e-6, _, _),
    "tungsten":         ("metal", 19250, 411, 173, 132, 4.5, 3422, 5.28e-8, _, _),
    "zinc":             ("metal", 7140, 108, 116, 388, 30.2, 419.5, 5.9e-8, _, _),
    "silicon":          ("semiconductor", 2329, 160, 149, 705, 2.6, 1414, _, 3.88, 1.12),
    "germanium":        ("semiconductor", 5323, 103, 60, 320, 5.9, 938, _, _, 0.66),
    "gallium arsenide": ("semiconductor", 5318, 86, 46, 330, 5.7, 1238, _, 3.8, 1.42),
    "gallium nitride":  ("semiconductor", 6150, 295, 130, 490, 5.6, _, _, 2.4, 3.4),
    "silicon carbide":  ("semiconductor", 3210, 410, 370, 690, 4.0, _, _, 2.65, 3.26),
    "diamond":          ("semiconductor", 3515, 1050, 2200, 509, 1.0, _, _, 2.42, 5.47),
    "alumina":          ("ceramic", 3950, 370, 30, 880, 8.1, 2072, _, 1.77, _),
    "sapphire":         ("ceramic", 3980, 400, 40, 760, 5.8, 2040, _, 1.77, _),
    "aluminium nitride": ("ceramic", 3260, 320, 180, 740, 4.5, _, _, _, 6.0),
    "macor":            ("ceramic", 2520, 67, 1.46, 790, 9.3, _, _, _, _),
    "concrete":         ("ceramic", 2400, 30, 1.7, 880, 10, _, _, _, _),
    "fused silica":     ("glass", 2200, 73, 1.38, 740, 0.55, _, _, 1.458, _),
    "borosilicate glass": ("glass", 2230, 63, 1.14, 830, 3.3, _, _, 1.474, _),
    "bk7 glass":        ("glass", 2510, 82, 1.11, 858, 7.1, _, _, 1.517, _),
    "soda-lime glass":  ("glass", 2500, 72, 1.0, 840, 9, _, _, 1.52, _),
    "abs":              ("plastic", 1050, 2.3, 0.17, 1400, 90, _, _, _, _),
    "acrylic":          ("plastic", 1180, 3.1, 0.19, 1470, 70, _, _, 1.49, _),
    "nylon 6/6":        ("plastic", 1140, 2.9, 0.25, 1700, 80, 264, _, _, _),
    "peek":             ("plastic", 1300, 3.6, 0.25, 1340, 47, 343, _, _, _),
    "petg":             ("plastic", 1270, 2.1, 0.2, 1200, 68, _, _, _, _),
    "pla":              ("plastic", 1240, 3.5, 0.13, 1800, 68, 160, _, _, _),
    "polycarbonate":    ("plastic", 1200, 2.4, 0.2, 1200, 68, _, _, 1.585, _),
    "hdpe":             ("plastic", 950, 0.9, 0.48, 1900, 120, 130, _, _, _),
    "ptfe":             ("plastic", 2200, 0.5, 0.25, 1000, 125, 327, _, 1.35, _),
    "kapton":           ("plastic", 1420, 2.5, 0.12, 1090, 20, _, _, 1.7, _),
    "fr4":              ("composite", 1850, 24, 0.3, 1100, 14, _, _, _, _),
    "water":            ("liquid", 998, _, 0.6, 4182, _, 0, _, 1.333, _),
    "ethanol":          ("liquid", 789, _, 0.17, 2440, _, -114.1, _, 1.361, _),
    "mercury":          ("liquid", 13534, _, 8.3, 140, _, -38.8, 9.6e-7, _, _),
    "air":              ("gas", 1.204, _, 0.026, 1005, _, _, _, 1.00027, _),
}
ALIASES = {
    "aluminum": "aluminium", "al": "aluminium", "6061": "aluminium 6061", "aluminum 6061": "aluminium 6061",
    "steel": "carbon steel", "mild steel": "carbon steel", "stainless": "stainless steel 304",
    "stainless steel": "stainless steel 304", "304": "stainless steel 304", "cu": "copper", "au": "gold",
    "ag": "silver", "fe": "iron", "pb": "lead", "ti": "titanium", "w": "tungsten", "ni": "nickel", "pt": "platinum",
    "si": "silicon", "ge": "germanium", "gaas": "gallium arsenide", "gan": "gallium nitride", "sic": "silicon carbide",
    "al2o3": "alumina", "aln": "aluminium nitride", "aluminum nitride": "aluminium nitride", "quartz glass": "fused silica",
    "fused quartz": "fused silica", "pyrex": "borosilicate glass", "borosilicate": "borosilicate glass",
    "bk7": "bk7 glass", "n-bk7": "bk7 glass", "glass": "soda-lime glass", "window glass": "soda-lime glass",
    "plexiglass": "acrylic", "perspex": "acrylic", "pmma": "acrylic", "nylon": "nylon 6/6", "pc": "polycarbonate",
    "polyethylene": "hdpe", "teflon": "ptfe", "polyimide": "kapton", "pcb": "fr4", "fr-4": "fr4",
    "ti-6al-4v": "titanium ti-6al-4v", "ti64": "titanium ti-6al-4v", "grade 5 titanium": "titanium ti-6al-4v",
}
PROP_WORDS = {
    "youngs_modulus": ("young", "stiff", "elastic", "modulus"), "thermal_conductivity": ("thermal cond", "heat cond"),
    "specific_heat": ("specific heat", "heat cap"), "expansion": ("expan", "cte"), "melting_point": ("melt",),
    "resistivity": ("resist", "electrical"), "refractive_index": ("refract", "index"), "band_gap": ("gap",),
    "density": ("dens", "heav", "light", "weight"),
}

PLUGIN = {
    "name": "materials",
    "description": (
        "Reference table of about 55 metals, semiconductors, ceramics, glasses, plastics and fluids at room "
        "temperature; use it instead of recalling values. lookup: one material (optionally one property). compare: "
        "several, comma separated. rank: order by a property, with min / max on it and an optional kind. expansion: how much "
        "a length changes with temperature. Properties: density, Young's modulus, thermal conductivity, specific "
        "heat, expansion, melting point, resistivity, refractive index, band gap."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["lookup", "compare", "rank", "expansion"]},
            "material": {"type": "STRING", "description": "Name(s), e.g. 'copper' or 'copper, aluminium 6061'"},
            "property": {"type": "STRING", "enum": _KEYS},
            "kind": {"type": "STRING", "enum": sorted({r[0] for r in TABLE.values()})},
            "min": {"type": "NUMBER", "description": "rank: smallest value, in the unit the table shows"},
            "max": {"type": "NUMBER", "description": "rank: largest value"},
            "lowest_first": {"type": "BOOLEAN", "description": "rank: smallest at the top"},
            "length": {"type": "STRING", "description": "expansion: e.g. '2 m'"},
            "delta_t": {"type": "NUMBER", "description": "expansion: temperature change in °C"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Material properties: look up, compare, rank, thermal expansion.",
}


def find(name: str) -> str:
    n = re.sub(r"\s+", " ", (name or "").strip().lower())
    if not n:
        raise ValueError("which material?")
    n = ALIASES.get(n, n)
    if n in TABLE:
        return n
    hits = [k for k in TABLE if n in k]
    if len(hits) == 1:
        return hits[0]
    close = difflib.get_close_matches(n, [*TABLE, *ALIASES], n=3, cutoff=0.8)
    if close and len(n) > 3:
        return ALIASES.get(close[0], close[0])
    raise ValueError(f"'{name}' isn't in the table" + (f"; I have {', '.join(hits)}" if hits else ""))


def prop_key(text: str) -> str:
    t = (text or "").strip().lower().replace("_", " ")
    for k in _KEYS:
        if t == k.replace("_", " "):
            return k
    for k, words in PROP_WORDS.items():
        if any(w in t for w in words):
            return k
    raise ValueError(f"I don't have the property '{text}'")


def get(material: str, prop: str):
    return TABLE[material][1 + _KEYS.index(prop)]


def shown(prop: str, v) -> str:
    if v is None:
        return "not listed"
    unit = PROPS[prop][1]
    num = f"{v:.3g}".replace("e-0", "e-") if prop == "resistivity" else f"{v:g}"
    return f"{num} {unit}".strip()


def _materials(p: dict) -> list[str]:
    return list(dict.fromkeys(find(m) for m in re.split(r",|;| vs\.? | and ", str(p.get("material") or "")) if m.strip()))


def lookup(p):
    m = find(str(p.get("material") or ""))
    if p.get("property"):
        k = prop_key(p["property"])
        v = get(m, k)
        if v is None:
            return f"The table has no {PROPS[k][0]} for {m}"
        return f"{PROPS[k][0][0].upper() + PROPS[k][0][1:]} of {m}: about {shown(k, v)}"
    return f"{m} ({TABLE[m][0]}): " + "; ".join(f"{PROPS[k][0]} {shown(k, get(m, k))}" for k in _KEYS
                                               if get(m, k) is not None)


def compare(p):
    ms = _materials(p)
    if len(ms) < 2:
        raise ValueError("name at least two materials")
    keys = [prop_key(p["property"])] if p.get("property") else _KEYS
    out = []
    for k in keys:
        vals = [get(m, k) for m in ms]
        if sum(v is not None for v in vals) >= 2:
            line = f"{PROPS[k][0]}: " + ", ".join(f"{m} {shown(k, v)}" for m, v in zip(ms, vals))
            if len(ms) == 2 and k != "melting_point" and vals[1]:
                line += f" (ratio {vals[0] / vals[1]:.3g})"
            out.append(line)
    if not out:
        raise ValueError("the table can't compare those on that")
    return "\n".join(out)


def rank(p):
    k = prop_key(str(p.get("property") or ""))
    lo = float(p["min"]) if p.get("min") not in (None, "") else float("-inf")
    hi = float(p["max"]) if p.get("max") not in (None, "") else float("inf")
    kind = str(p.get("kind") or "")
    rows = [(get(m, k), m) for m in TABLE if get(m, k) is not None and lo <= get(m, k) <= hi
            and (not kind or TABLE[m][0] == kind)]
    if not rows:
        raise ValueError("nothing in the table fits those limits")
    rows.sort(reverse=not p.get("lowest_first"))
    more = f"\n({len(rows) - 10} more fit)" if len(rows) > 10 else ""
    return f"By {PROPS[k][0]}:\n" + "\n".join(f"{m}: {shown(k, v)}" for v, m in rows[:10]) + more


def expansion(p):
    from plugins import _units
    m = find(str(p.get("material") or ""))
    a = get(m, "expansion")
    if a is None:
        raise ValueError(f"the table has no thermal expansion for {m}")
    if p.get("delta_t") in (None, ""):
        raise ValueError("I need the temperature change")
    q = _units.parse(str(p.get("length") or ""))
    if q.d != _units.L or q.v <= 0:
        raise ValueError("the length needs a unit, such as 2 m")
    d = q.v * a * 1e-6 * float(p["delta_t"])
    size = f"{abs(d) * 1000:.3g} mm" if abs(d) >= 1e-4 else f"{abs(d) * 1e6:.3g} µm"
    return f"{str(p['length']).strip()} of {m} {'grows' if d >= 0 else 'shrinks'} by about {size}"


ACTIONS = {"lookup": lookup, "compare": compare, "rank": rank, "expansion": expansion}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    fn = ACTIONS.get(str(p.get("action") or "lookup").strip().lower())
    if fn is None:
        return "I can look up, compare or rank materials, or work out thermal expansion."
    try:
        text = fn(p)
    except (ValueError, TypeError) as e:
        return f"I can't answer that: {e}."
    except Exception as e:
        return f"The materials table hit an error: {e}"
    if player is not None:
        try:
            player.show_content("MATERIALS", text)
        except Exception:
            pass
    return text + "\n(typical room temperature values)"
