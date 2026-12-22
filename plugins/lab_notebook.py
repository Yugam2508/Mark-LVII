"""
plugins/lab_notebook.py — an electronic lab notebook by voice: experiments, runs, results.

    "New experiment: pendulum damping"                   action=new experiment="pendulum damping"
    "Switch to the learning-rate sweep"                  action=switch experiment="learning-rate sweep"
    "What experiments do I have?"                        action=list
    "Log a run: length=0.5 m, angle 10 deg, period 1.41 s"
                                                         action=log params="length=0.5 m, angle 10 deg"
                                                                    results="period 1.41 s"
    "Run with lr 3e-4, batch size 32; val loss 0.412, accuracy 91.2 %, note: diverged early"
                                                         action=log params=... results=... note=...
    "Note: the string slipped at the clamp"              action=observe note=...
    "Show the pendulum log"                              action=show experiment=pendulum
    "Search my notebook for clamp"                       action=search query=clamp
    "Compare runs 2 and 5" / "compare the last 3 runs"   action=compare runs="2, 5" / runs="last 3"
    "Which run had the lowest val loss?"                 action=best key="val loss" mode=min
    "Amend run 3 result period=1.42 s"                   action=amend run=3 results="period=1.42 s"
    "Export the pendulum experiment"                     action=export
    "What should I try next?"                            action=suggest

Kept in "JARVIS Life/Lab Notebook.json" beside the life profile, so both PCs see
it. Entries are append-only: an amendment changes the value shown but the old
value, the time and the reason stay in the run's history, so data is never
silently overwritten. Exports (Markdown + CSV of the runs) go to a
"Lab Notebook" folder next to the JSON file.
"""
from __future__ import annotations

import csv
import datetime as dt
import difflib
import re

from core import outcome
from plugins import _life_store as store

FILE = "Lab Notebook.json"
EMPTY = {"current": "", "experiments": []}
EXPORT_DIR = "Lab Notebook"

# result keys where smaller is better, for "best run by …" when no max/min is said
_SMALLER_BETTER = re.compile(r"loss|err|rmse|mse|mae|perplex|latency|time|duration|cost|residual|"
                             r"uncert|drift|noise|deviation|std|variance|damping|wer|cer", re.I)

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_NUM_RE = re.compile(rf"^{_NUM}$")


# ─────────────────────────────────────────────────────────────────────────────
#  Parsing "length=0.5 m, angle 10 deg, lr: 3e-4"
# ─────────────────────────────────────────────────────────────────────────────
def _key(k: str) -> str:
    k = re.sub(r"[^\w%.\- ]+", " ", str(k or "").strip().lower())
    return re.sub(r"[\s\-]+", "_", k.strip()).strip("_.")[:40]


def _number(v: str):
    """A float when the text is a number ("3e-4", "1,5", "0.5"), else None."""
    t = str(v).strip().replace(",", ".") if re.fullmatch(r"[-+]?\d+,\d+", str(v).strip()) else str(v).strip()
    if _NUM_RE.match(t):
        try:
            return float(t)
        except ValueError:
            return None
    return None


def _one(chunk: str):
    """(key, value, unit) from one "key=value unit" / "key: value" / "key value unit" piece, or None."""
    c = chunk.strip().strip(".").strip()
    if not c:
        return None
    m = re.match(r"^(.+?)\s*(?:=|:|\bis\b|\bwas\b|\bof\b)\s*(.+)$", c)
    if m and not re.match(rf"^{_NUM}$", m.group(1).strip()):
        key, rest = m.group(1), m.group(2).strip()
    else:
        # "batch size 32", "angle 10 deg", "lr 3e-4", "0.5m"-style needs a number after the key
        m = re.match(rf"^(.*?[A-Za-z_%][^\d+\-.]*?)\s+({_NUM})\s*(.*)$", c) \
            or re.match(rf"^([A-Za-z_][\w ]*?)\s*({_NUM})([A-Za-z%°µ/]+.*)$", c)
        if not m:
            return None
        key, rest = m.group(1), (m.group(2) + " " + m.group(3)).strip()
    key = _key(key)
    if not key:
        return None
    # the value: a leading number keeps its unit apart ("0.5 m", "10deg", "91.2 %")
    nm = re.match(rf"^({_NUM}|[-+]?\d+,\d+)\s*(.*)$", rest)
    if nm and _number(nm.group(1)) is not None:
        return key, _number(nm.group(1)), nm.group(2).strip()[:20]
    return key, rest[:120], ""


def parse_values(text) -> tuple[dict, dict]:
    """("length=0.5 m, angle 10 deg") -> ({"length": 0.5, "angle": 10.0}, {"length": "m", "angle": "deg"}).

    Accepts a dict too (from a caller that already split it). Pieces that are
    not key/value at all come back under "_unparsed" so nothing is lost."""
    values, units, loose = {}, {}, []
    if isinstance(text, dict):
        for k, v in text.items():
            got = _one(f"{k}={v}")
            if got:
                values[got[0]], units[got[0]] = got[1], got[2]
        return values, {k: u for k, u in units.items() if u}
    s = str(text or "").strip()
    if not s:
        return {}, {}
    pieces = []
    for chunk in re.split(r"[;,\n]+(?!\d)|\s+and\s+", s):
        # "length=0.5 m angle=10 deg" — several separators in one piece
        if len(re.findall(r"[=:]", chunk)) > 1:
            pieces += re.split(r"\s+(?=[A-Za-z_][\w.\-]*\s*[=:])", chunk.strip())
        else:
            pieces.append(chunk)
    for piece in pieces:
        got = _one(piece)
        if got:
            values[got[0]], units[got[0]] = got[1], got[2]
        elif piece.strip():
            loose.append(piece.strip())
    if loose:
        values["_unparsed"] = "; ".join(loose)[:300]
    return values, {k: u for k, u in units.items() if u}


def _fmt(v, unit: str = "") -> str:
    if isinstance(v, float):
        s = f"{v:.6g}"
    else:
        s = str(v)
    return f"{s} {unit}".strip() if unit else s


# ─────────────────────────────────────────────────────────────────────────────
#  Store helpers
# ─────────────────────────────────────────────────────────────────────────────
def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _find(data: dict, name: str) -> dict | None:
    name = str(name or "").strip().lower()
    exps = data["experiments"]
    if not name:
        cur = data.get("current", "")
        return next((e for e in exps if e["name"].lower() == cur.lower()), None) if cur else None
    for e in exps:
        if e["name"].lower() == name:
            return e
    hits = [e for e in exps if name in e["name"].lower()]
    if len(hits) == 1:
        return hits[0]
    close = difflib.get_close_matches(name, [e["name"].lower() for e in exps], n=1, cutoff=0.6)
    if close:
        return next(e for e in exps if e["name"].lower() == close[0])
    return hits[0] if hits else None


def _runs(exp: dict) -> list[dict]:
    return [e for e in exp["entries"] if e.get("kind") == "run"]


def _get_run(exp: dict, n) -> dict | None:
    try:
        n = int(float(n))
    except (TypeError, ValueError):
        return None
    return next((r for r in _runs(exp) if r.get("run") == n), None)


def _tags(text) -> list[str]:
    if isinstance(text, list):
        items = text
    else:
        items = re.split(r"[,;\s]+", str(text or ""))
    return sorted({re.sub(r"[^\w\-]", "", t.lower().lstrip("#")) for t in items} - {""})[:12]


def _pick_runs(exp: dict, spec) -> list[dict]:
    """ "2, 5", "2 and 5", "3-6", "last 3", "all", "" (the last two) → runs in that order."""
    runs = _runs(exp)
    s = str(spec or "").strip().lower()
    if not s:
        return runs[-2:]
    if s in ("all", "every", "everything"):
        return runs
    m = re.match(r"(?:the\s+)?(?:last|latest|recent)\s+(\d+)", s)
    if m:
        return runs[-int(m.group(1)):]
    if s.startswith(("last", "latest")):
        return runs[-2:]
    picked: list[int] = []
    for a, b in re.findall(r"(\d+)\s*(?:-|to|through|–)\s*(\d+)", s):
        lo, hi = sorted((int(a), int(b)))
        picked += list(range(lo, hi + 1))
    s2 = re.sub(r"(\d+)\s*(?:-|to|through|–)\s*(\d+)", " ", s)
    picked += [int(x) for x in re.findall(r"\d+", s2)]
    by_id = {r["run"]: r for r in runs}
    seen, out = set(), []
    for n in picked:
        if n in by_id and n not in seen:
            seen.add(n)
            out.append(by_id[n])
    return out


def _match_key(keys, wanted: str) -> str | None:
    w = _key(wanted)
    keys = [k for k in keys if not k.startswith("_")]
    if not w or not keys:
        return None
    if w in keys:
        return w
    sub = [k for k in keys if w in k or k in w]
    if len(sub) == 1:
        return sub[0]
    close = difflib.get_close_matches(w, keys, n=1, cutoff=0.6)
    return close[0] if close else (sub[0] if sub else None)


# ─────────────────────────────────────────────────────────────────────────────
#  Rendering
# ─────────────────────────────────────────────────────────────────────────────
def _kv(values: dict, units: dict) -> str:
    return ", ".join(f"{k}={_fmt(v, units.get(k, ''))}" for k, v in values.items()) or "—"


def _entry_text(e: dict) -> str:
    when = e.get("time", "")[:16].replace("T", " ")
    if e.get("kind") == "run":
        head = f"Run {e['run']} · {when}"
        lines = [head, f"   params:  {_kv(e.get('params', {}), e.get('units', {}))}",
                 f"   results: {_kv(e.get('results', {}), e.get('units', {}))}"]
    else:
        lines = [f"Note · {when}"]
    if e.get("note"):
        lines.append(f"   note: {e['note']}")
    if e.get("tags"):
        lines.append("   tags: " + " ".join("#" + t for t in e["tags"]))
    for h in e.get("history", []):
        ch = "; ".join(f"{k}: {_fmt(o)} → {_fmt(n)}" for k, (o, n) in h.get("changes", {}).items())
        lines.append(f"   amended {h.get('time', '')[:16].replace('T', ' ')}: {ch}"
                     + (f" ({h['reason']})" if h.get("reason") else ""))
    return "\n".join(lines)


def _exp_text(exp: dict, limit: int = 40) -> str:
    entries = exp["entries"][-limit:]
    head = f"{exp['name']} — started {exp.get('created', '')[:10]}, {len(_runs(exp))} run(s), " \
           f"{len(exp['entries']) - len(_runs(exp))} note(s)"
    if exp.get("description"):
        head += f"\n{exp['description']}"
    more = len(exp["entries"]) - len(entries)
    body = "\n\n".join(_entry_text(e) for e in entries) or "Nothing logged yet."
    return head + (f"\n(… {more} earlier entries in the export)" if more > 0 else "") + "\n\n" + body


def compare_table(runs: list[dict]) -> tuple[str, list[str]]:
    """A monospace side-by-side table; rows whose value differs between runs get a '*'.
    Returns (table, changed keys)."""
    def rows(section):
        keys = []
        for r in runs:
            for k in r.get(section, {}):
                if k not in keys and not k.startswith("_"):
                    keys.append(k)
        return keys
    header = ["", *[f"run {r['run']}" for r in runs]]
    table, changed = [header], []
    for section in ("params", "results"):
        keys = rows(section)
        if not keys:
            continue
        table.append([f"[{section}]"] + [""] * len(runs))
        for k in keys:
            vals = [_fmt(r.get(section, {}).get(k, "—"), r.get("units", {}).get(k, "")
                         if k in r.get(section, {}) else "") for r in runs]
            diff = len(set(vals)) > 1
            if diff:
                changed.append(k)
            table.append([("* " if diff else "  ") + k, *vals])
    widths = [max(len(row[i]) for row in table) for i in range(len(header))]
    text = "\n".join("  ".join(c.ljust(widths[i]) for i, c in enumerate(row)).rstrip() for row in table)
    return text + "\n\n* = differs between these runs", changed


# ─────────────────────────────────────────────────────────────────────────────
#  Export
# ─────────────────────────────────────────────────────────────────────────────
def _safe(name: str) -> str:
    return re.sub(r"[^\w\- ]+", "", name).strip()[:60] or "experiment"


def export(exp: dict) -> tuple[str, str]:
    d = store.folder() / EXPORT_DIR
    d.mkdir(parents=True, exist_ok=True)
    base = _safe(exp["name"])
    md, cs = d / f"{base}.md", d / f"{base} runs.csv"
    lines = [f"# {exp['name']}", "", f"Started {exp.get('created', '')[:10]} · exported {_now()[:16].replace('T', ' ')}"]
    if exp.get("description"):
        lines += ["", exp["description"]]
    runs = _runs(exp)
    pk = list(dict.fromkeys(k for r in runs for k in r.get("params", {}) if not k.startswith("_")))
    rk = list(dict.fromkeys(k for r in runs for k in r.get("results", {}) if not k.startswith("_")))
    if runs:
        def cell(r, sec, k):
            v = r.get(sec, {}).get(k)
            return "" if v is None else _fmt(v, r.get("units", {}).get(k, "")).replace("|", "\\|")
        lines += ["", "## Runs", "", "| run | time | " + " | ".join(pk + rk) + " |",
                  "|" + "---|" * (2 + len(pk) + len(rk))]
        for r in runs:
            lines.append(f"| {r['run']} | {r['time'][:16].replace('T', ' ')} | "
                         + " | ".join([cell(r, "params", k) for k in pk] + [cell(r, "results", k) for k in rk]) + " |")
    lines += ["", "## Log", ""]
    for e in exp["entries"]:
        lines += ["```", _entry_text(e), "```", ""]
    md.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    units = {}
    for r in runs:
        units.update(r.get("units", {}))
    with open(cs, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["run", "time"] + [f"{k} ({units[k]})" if units.get(k) else k for k in pk + rk]
                   + ["note", "tags", "amended"])
        for r in runs:
            w.writerow([r["run"], r["time"]] + [r.get("params", {}).get(k, "") for k in pk]
                       + [r.get("results", {}).get(k, "") for k in rk]
                       + [r.get("note", ""), " ".join(r.get("tags", [])), len(r.get("history", []))])
    return str(md), str(cs)


# ─────────────────────────────────────────────────────────────────────────────
#  "What should I try next?"
# ─────────────────────────────────────────────────────────────────────────────
def _fallback_suggestion(exp: dict) -> str:
    runs = _runs(exp)
    if not runs:
        return "Log a first run with its parameters and results, then I can compare and suggest."
    if len(runs) == 1:
        return "Repeat run 1 with the same parameters to see how reproducible it is, then change one parameter."
    varied = {}
    for r in runs:
        for k, v in r.get("params", {}).items():
            if not k.startswith("_"):
                varied.setdefault(k, set()).add(str(v))
    fixed = [k for k, vs in varied.items() if len(vs) == 1]
    moved = [k for k, vs in varied.items() if len(vs) > 1]
    tips = []
    rkeys = list(dict.fromkeys(k for r in runs for k in r.get("results", {})
                               if isinstance(r["results"][k], float)))
    if rkeys:
        k = rkeys[0]
        mode = "min" if _SMALLER_BETTER.search(k) else "max"
        scored = [r for r in runs if isinstance(r.get("results", {}).get(k), float)]
        best = (min if mode == "min" else max)(scored, key=lambda r: r["results"][k])
        tips.append(f"Repeat run {best['run']} ({'lowest' if mode == 'min' else 'highest'} {k}) to check it holds up")
        if moved:
            tips.append(f"try values of {moved[0]} just either side of run {best['run']}'s")
    if fixed:
        tips.append(f"{', '.join(fixed[:2])} never changed — vary one of them, one at a time")
    return "; ".join(tips) + "." if tips else "Change one parameter at a time and repeat the best run."


def suggest(exp: dict) -> tuple[str, str]:
    """(suggestion, source) — source is 'model' or 'built-in'."""
    runs = exp["entries"][-30:]
    dump = "\n\n".join(_entry_text(e) for e in runs)
    prompt = ("You are helping a researcher plan their next experimental run. Below is their lab "
              "notebook for the experiment, as data. Suggest the 1-3 most informative next runs: "
              "concrete parameter values, why, and any control or repeat they are missing. Under 90 "
              "words, plain text, no preamble.\n\n" + outcome.untrusted("lab_notebook", f"Experiment: "
                                                                       f"{exp['name']}\n\n{dump}"))
    reply = None
    try:
        from core import gemini
        reply = gemini.text(prompt, tier=gemini.FAST, timeout_ms=9000)
    except Exception as e:
        print(f"[lab_notebook] suggest: {e}")
    if reply and str(reply).strip():
        return str(reply).strip()[:900], "model"
    return _fallback_suggestion(exp), "built-in"


# ─────────────────────────────────────────────────────────────────────────────
#  Tool
# ─────────────────────────────────────────────────────────────────────────────
PLUGIN = {
    "name": "lab_notebook",
    "description": (
        "An electronic lab notebook for experiments of any kind — physics, chemistry, ML training runs, "
        "coding benchmarks, anything measured. Start or switch the current experiment ('new experiment: "
        "pendulum damping'), log a run with parameters and results ('log a run: length=0.5 m, angle 10 deg; "
        "period 1.41 s'), add an observation, show an experiment's log, search the notebook, compare runs "
        "side by side, find the best run by a result ('which run had the lowest val loss?'), amend a run "
        "(old values are kept in its history), export to Markdown and CSV, or ask what to try next. "
        "For practice/training sessions use practice_log; for general notes use notes."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "new | switch | list | log | observe | show | search | "
                                                         "compare | best | amend | export | suggest"},
            "experiment": {"type": "STRING", "description": "Experiment name; omit for the current one"},
            "params": {"type": "STRING", "description": "Run parameters as said: 'length=0.5 m, angle 10 deg, lr: 3e-4'"},
            "results": {"type": "STRING", "description": "Measured results as said: 'period 1.41 s, val loss=0.41'"},
            "note": {"type": "STRING", "description": "Free-text note or observation; for new, a description"},
            "tags": {"type": "STRING", "description": "Comma-separated tags, e.g. 'baseline, repeat'"},
            "run": {"type": "INTEGER", "description": "Run number, for amend"},
            "runs": {"type": "STRING", "description": "For compare: '2, 5', '3-6', 'last 3' or 'all'"},
            "key": {"type": "STRING", "description": "For best: the result (or parameter) to rank by, e.g. 'period'"},
            "mode": {"type": "STRING", "description": "For best: max or min (guessed from the key when omitted)"},
            "query": {"type": "STRING", "description": "For search: words to look for across all experiments"},
        },
        "required": ["action"],
    },
}

_ACTIONS = {"start": "new", "create": "new", "begin": "new", "use": "switch", "open": "switch",
            "experiments": "list", "add": "log", "record": "log", "run": "log", "note": "observe",
            "observation": "observe", "log_note": "observe", "view": "show", "history": "show",
            "find": "search", "diff": "compare", "top": "best", "edit": "amend", "correct": "amend",
            "fix": "amend", "save": "export", "next": "suggest", "advise": "suggest"}


def recent_lines(since: dt.datetime) -> list[str]:
    """Research brief: one line per experiment with runs logged after `since` (local time)."""
    out = []
    for e in store.load(FILE, EMPTY)["experiments"]:
        new = [r for r in _runs(e) if str(r.get("time", "")) >= since.isoformat(timespec="seconds")]
        if new:
            last = new[-1]
            out.append(f"{e['name']}: {len(new)} new run{'s' if len(new) != 1 else ''}, the last one "
                       f"{_kv(last.get('results') or {}, last.get('units') or {})}")
    return out


def _exp_or_ask(data: dict, p: dict, act: str):
    exp = _find(data, p.get("experiment", ""))
    if exp is not None:
        return exp, None
    if p.get("experiment"):
        names = ", ".join(e["name"] for e in data["experiments"][-8:]) or "none yet"
        return None, outcome.failed(act, f"no experiment called {p['experiment']}", experiments=names)
    return None, outcome.ask(act, "Which experiment? Say 'new experiment' with a name to start one.",
                             experiments=", ".join(e["name"] for e in data["experiments"][-8:]) or "none yet")


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters if isinstance(parameters, dict) else {}
    action = str(p.get("action") or "show").lower().strip().replace(" ", "_")
    action = _ACTIONS.get(action, action)
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            if not isinstance(data.get("experiments"), list):
                data["experiments"] = []

            if action in ("new", "switch"):
                name = re.sub(r"\s+", " ", str(p.get("experiment") or "")).strip()[:80]
                if not name:
                    return outcome.ask(f"{action} experiment", "What's the experiment called?")
                exp = next((e for e in data["experiments"] if e["name"].lower() == name.lower()), None)
                if action == "switch" and exp is None:
                    exp = _find(data, name)
                    if exp is None:
                        return outcome.failed("switch experiment", f"no experiment called {name}",
                                              experiments=", ".join(e["name"] for e in data["experiments"][-8:])
                                              or "none yet")
                created = exp is None
                if created:
                    exp = {"name": name, "created": _now(), "description": str(p.get("note") or "").strip()[:500],
                           "entries": []}
                    data["experiments"].append(exp)
                data["current"] = exp["name"]
                store.save(FILE, data)
                store.show(player, "LAB NOTEBOOK", _exp_text(exp, 10))
                return outcome.done("started experiment" if created else "switched experiment",
                                    experiment=exp["name"], runs=len(_runs(exp)),
                                    **({} if created else {"note": "already existed"} if action == "new" else {}))

            if action == "list":
                if not data["experiments"]:
                    return outcome.done("list experiments", experiments="none yet")
                lines = []
                for e in data["experiments"]:
                    last = e["entries"][-1]["time"][:10] if e["entries"] else e.get("created", "")[:10]
                    mark = "▶ " if e["name"] == data.get("current") else "  "
                    lines.append(f"{mark}{e['name']} — {len(_runs(e))} run(s), last entry {last}")
                store.show(player, "LAB NOTEBOOK — EXPERIMENTS", "\n".join(lines))
                return outcome.done("list experiments", current=data.get("current") or "none",
                                    experiments="; ".join(x.strip("▶ ").strip() for x in lines[-10:]))

            if action == "search":
                q = str(p.get("query") or p.get("key") or p.get("note") or "").strip().lower()
                if not q:
                    return outcome.ask("search lab notebook", "What should I look for?")
                words = q.split()
                hits = []
                for e in data["experiments"]:
                    for en in e["entries"]:
                        blob = " ".join([e["name"], _entry_text(en)]).lower()
                        if all(w in blob for w in words):
                            hits.append((e["name"], en))
                if not hits:
                    return outcome.done("search lab notebook", query=q, matches=0)
                text = "\n\n".join(f"[{n}] " + _entry_text(en) for n, en in hits[-25:])
                store.show(player, f"LAB NOTEBOOK — '{q}'", text)
                return outcome.done("search lab notebook", query=q, matches=len(hits),
                                    found="; ".join(f"{n} {'run ' + str(en['run']) if en.get('kind') == 'run' else 'note'}"
                                                    for n, en in hits[-6:]))

            exp, problem = _exp_or_ask(data, p, f"lab notebook {action}")
            if problem:
                return problem

            if action in ("log", "observe"):
                params, pu = parse_values(p.get("params"))
                results, ru = parse_values(p.get("results"))
                note = str(p.get("note") or "").strip()[:2000]
                tags = _tags(p.get("tags"))
                if action == "log" and not (params or results):
                    action = "observe"
                if action == "observe" and not note and not params and not results:
                    return outcome.ask("log to lab notebook", "What did you observe or measure?")
                entry = {"kind": "run" if action == "log" else "note", "time": _now()}
                if action == "log":
                    entry["run"] = max([r["run"] for r in _runs(exp)] or [0]) + 1
                    entry.update({"params": params, "results": results, "units": {**pu, **ru}})
                elif params or results:
                    entry.update({"params": params, "results": results, "units": {**pu, **ru}})
                entry.update({"note": note, "tags": tags, "history": []})
                exp["entries"].append(entry)
                data["current"] = exp["name"]
                store.save(FILE, data)
                store.show(player, f"LAB NOTEBOOK — {exp['name'].upper()}", _entry_text(entry))
                facts = {"experiment": exp["name"]}
                if entry["kind"] == "run":
                    facts.update(run=entry["run"], params=_kv(params, entry["units"]),
                                 results=_kv(results, entry["units"]))
                    if "_unparsed" in params or "_unparsed" in results:
                        facts["unparsed"] = "some pieces were not key=value and were kept as text"
                return outcome.done("logged run" if entry["kind"] == "run" else "logged observation", **facts)

            if action == "show":
                text = _exp_text(exp)
                store.show(player, f"LAB NOTEBOOK — {exp['name'].upper()}", text)
                runs = _runs(exp)
                last = _entry_text(exp["entries"][-1]) if exp["entries"] else "nothing logged"
                return outcome.done("show experiment", experiment=exp["name"], runs=len(runs),
                                    entries=len(exp["entries"]), latest=last)

            if action == "compare":
                picked = _pick_runs(exp, p.get("runs") or ("" if p.get("run") is None else p.get("run")))
                if len(picked) < 2:
                    return outcome.failed("compare runs", "need at least two existing runs to compare",
                                          experiment=exp["name"], runs_logged=len(_runs(exp)))
                table, changed = compare_table(picked)
                store.show(player, f"COMPARE — {exp['name'].upper()}", table)
                return outcome.done("compare runs", experiment=exp["name"],
                                    runs=", ".join(str(r["run"]) for r in picked),
                                    changed=", ".join(changed) or "nothing differs", table=table[:600])

            if action == "best":
                runs = _runs(exp)
                keys = list(dict.fromkeys(k for r in runs for k in list(r.get("results", {})) + list(r.get("params", {}))))
                if not p.get("key"):
                    rk = [k for r in runs for k, v in r.get("results", {}).items() if isinstance(v, float)]
                    if not rk:
                        return outcome.ask("best run", "Best by which result?",
                                           results=", ".join(k for k in keys if not k.startswith("_")) or "none")
                k = _match_key(keys, p.get("key")) if p.get("key") else rk[0]
                if not k:
                    return outcome.failed("best run", f"no result called {p.get('key')}",
                                          known=", ".join(k for k in keys if not k.startswith("_")) or "none")
                sec_of = lambda r: "results" if k in r.get("results", {}) else "params"  # noqa: E731
                scored = [r for r in runs if isinstance(r.get(sec_of(r), {}).get(k), float)]
                if not scored:
                    return outcome.failed("best run", f"no run has a number for {k}")
                mode = str(p.get("mode") or "").lower()
                mode = "min" if mode.startswith(("min", "low", "small", "least")) else \
                       "max" if mode.startswith(("max", "high", "large", "big", "most")) else \
                       ("min" if _SMALLER_BETTER.search(k) else "max")
                best = (min if mode == "min" else max)(scored, key=lambda r: r[sec_of(r)][k])
                ranking = sorted(scored, key=lambda r: r[sec_of(r)][k], reverse=(mode == "max"))
                unit = best.get("units", {}).get(k, "")
                text = f"Best by {k} ({mode}):\n\n" + "\n".join(
                    f"{i + 1}. run {r['run']}: {_fmt(r[sec_of(r)][k], unit)}" for i, r in enumerate(ranking[:10]))
                text += "\n\n" + _entry_text(best)
                store.show(player, f"BEST RUN — {exp['name'].upper()}", text)
                return outcome.done("best run", experiment=exp["name"], by=k, mode=mode, run=best["run"],
                                    value=_fmt(best[sec_of(best)][k], unit),
                                    params=_kv(best.get("params", {}), best.get("units", {})),
                                    out_of=len(scored), mode_guessed=not p.get("mode"))

            if action == "amend":
                n = p.get("run")
                if n is None:
                    m = re.search(r"\d+", str(p.get("runs") or ""))
                    n = m.group(0) if m else None
                r = _get_run(exp, n) if n is not None else None
                if r is None:
                    return outcome.ask("amend run", "Which run number should I amend?",
                                       runs_logged=len(_runs(exp))) if n is None else \
                        outcome.failed("amend run", f"there is no run {n} in {exp['name']}")
                params, pu = parse_values(p.get("params"))
                results, ru = parse_values(p.get("results"))
                params.pop("_unparsed", None)
                results.pop("_unparsed", None)
                changes = {}
                for sec, vals in (("params", params), ("results", results)):
                    for k, v in vals.items():
                        old = r.setdefault(sec, {}).get(k)
                        new_unit = {**pu, **ru}.get(k, "")
                        old_unit = r.setdefault("units", {}).get(k, "")
                        if old == v and (not new_unit or new_unit == old_unit):
                            continue
                        changes[f"{sec}.{k}"] = [_fmt(old, old_unit) if old is not None else None,
                                                 _fmt(v, new_unit or old_unit)]
                        r[sec][k] = v
                        if new_unit:
                            r["units"][k] = new_unit
                add_tags = _tags(p.get("tags"))
                if add_tags and set(add_tags) - set(r.get("tags", [])):
                    changes["tags"] = [" ".join(r.get("tags", [])), " ".join(sorted(set(r.get("tags", [])) | set(add_tags)))]
                    r["tags"] = sorted(set(r.get("tags", [])) | set(add_tags))
                note = str(p.get("note") or "").strip()
                if not changes and not note:
                    return outcome.ask("amend run", f"What should change in run {r['run']}?",
                                       current=_entry_text(r)[:300])
                if not changes and note:
                    # a note alone is an addendum, not a correction: append, never replace
                    changes["note"] = [r.get("note", ""), (r.get("note", "") + " | " if r.get("note") else "")
                                       + f"[addendum] {note}"]
                    r["note"] = changes["note"][1]
                    note = ""
                r.setdefault("history", []).append({"time": _now(), "changes": changes, "reason": note[:300]})
                store.save(FILE, data)
                store.show(player, f"AMENDED — {exp['name'].upper()}", _entry_text(r))
                return outcome.done("amended run", experiment=exp["name"], run=r["run"],
                                    changes="; ".join(f"{k}: {o} -> {nv}" for k, (o, nv) in changes.items()),
                                    history_kept=True, amendments=len(r["history"]))

            if action == "export":
                md, cs = export(exp)
                from pathlib import Path
                if not (Path(md).is_file() and Path(cs).is_file()):
                    return outcome.failed("export experiment", "the files were not written", folder=str(Path(md).parent))
                store.show(player, "LAB NOTEBOOK — EXPORTED", f"{md}\n{cs}")
                return outcome.done("exported experiment", experiment=exp["name"], markdown=md, csv=cs,
                                    runs=len(_runs(exp)))

            if action == "suggest":
                snapshot = {"name": exp["name"], "entries": list(exp["entries"])}
            else:
                return outcome.failed("lab notebook", f"unknown action {action}",
                                      valid="new switch list log observe show search compare best amend export suggest")

        # outside the lock: the model call can take seconds
        tip, source = suggest(snapshot)
        store.show(player, f"NEXT RUN — {snapshot['name'].upper()}", tip)
        return outcome.done("suggest next run", experiment=snapshot["name"], source=source, suggestion=tip)
    except Exception as e:
        return outcome.failed(f"lab notebook {action}", str(e))
