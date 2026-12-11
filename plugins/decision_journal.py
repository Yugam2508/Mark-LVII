"""
plugins/decision_journal.py — write down big decisions and predictions, then
check later how they turned out, so you learn how well-calibrated you are.

    "Log a decision: take the summer research internship instead of the job,
     because I want a PhD. 70% sure I'll be glad by September."
        action=decide title="summer internship" choice="research internship"
        options="research internship, industry job" reasons="I want a PhD"
        expect="I'll be glad I chose it" confidence=70 review="September"
    "I predict the paper gets accepted, 60 percent, check on 1 March"
        action=predict claim="the paper gets accepted" confidence=60 review=2027-03-01
    "Which decisions are due for review?"            action=due
    "The internship turned out great, it came true"  action=resolve title=internship came_true=true
        outcome="loved it, got a recommendation letter"
    "How calibrated am I?"                            action=calibration
    "Show my decisions"                               action=list
    "Forget the internship decision"                  action=remove title=internship

A decision and a prediction are the same kind of entry: a claim about the
future with a confidence and a date to look back. A decision also records the
options and the reasons at the time, which memory usually rewrites later.
"How calibrated am I?" groups resolved entries by confidence (50-59 %, 60-69 %
…) and compares that with how often they came true, plus a Brier score
(0 is perfect, 0.25 is a coin flip).

Kept in "JARVIS Life/Decisions.json" beside the life profile, so both PCs
see it. The morning briefing mentions entries that are due for review.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Decisions.json"
EMPTY = {"entries": []}
DEFAULT_REVIEW_DAYS = 90

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def _today() -> dt.date:
    return dt.date.today()


def parse_review(text, today: dt.date | None = None) -> dt.date | None:
    """'2027-03-01', 'in 3 months', 'in 6 weeks', 'in 10 days', 'next year', 'September',
    '14 March' → a future date. None when not understood."""
    today = today or _today()
    s = str(text or "").strip().lower()
    if not s:
        return None
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        pass
    m = re.search(r"(\d+)\s*(day|week|month|year)s?", s)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        if unit == "day":
            return today + dt.timedelta(days=n)
        if unit == "week":
            return today + dt.timedelta(weeks=n)
        months = n * (12 if unit == "year" else 1)
        y, mo = divmod(today.month - 1 + months, 12)
        y, mo = today.year + y, mo + 1
        return dt.date(y, mo, min(today.day, 28))
    if re.search(r"\bnext year\b", s):
        return dt.date(today.year + 1, today.month, min(today.day, 28))
    if re.search(r"\bnext month\b", s):
        return parse_review("in 1 month", today)
    if re.search(r"\bnext week\b", s):
        return today + dt.timedelta(weeks=1)
    day = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\b", s)
    for word in re.findall(r"[a-z]+", s):
        if word[:3] in _MONTHS and (len(word) == 3 or word.startswith(word[:3])):
            mo = _MONTHS[word[:3]]
            d = int(day.group(1)) if day and 1 <= int(day.group(1)) <= 31 else 1
            try:
                cand = dt.date(today.year, mo, d)
            except ValueError:
                cand = dt.date(today.year, mo, 28)
            if cand <= today:
                cand = cand.replace(year=today.year + 1)
            return cand
    return None


def parse_confidence(value) -> int | None:
    """70, '70%', '0.7', 'seventy'-free: numbers only. Clamped to 1..99."""
    if value in (None, ""):
        return None
    m = re.search(r"\d+(?:\.\d+)?", str(value))
    if not m:
        return None
    x = float(m.group(0))
    if x <= 1 and "." in m.group(0):
        x *= 100
    return max(1, min(99, int(round(x))))


def _bool(v):
    if isinstance(v, bool):
        return v
    s = str(v or "").strip().lower()
    if s in ("true", "yes", "y", "1", "came true", "right", "correct"):
        return True
    if s in ("false", "no", "n", "0", "wrong", "didn't", "did not", "incorrect"):
        return False
    return None


def match(title: str, entries: list[dict], open_only: bool = False) -> tuple[dict | None, list[dict]]:
    """The entry the user means, by title or claim words. (entry, []) or (None, candidates)."""
    pool = [e for e in entries if not (open_only and e.get("resolved"))]
    q = re.sub(r"\s+", " ", str(title or "").strip().lower())
    if not q:
        return (pool[-1], []) if len(pool) == 1 else (None, pool[-5:])
    exact = [e for e in pool if e["title"].lower() == q]
    if exact:
        return exact[-1], []
    inside = [e for e in pool if q in e["title"].lower() or q in e.get("claim", "").lower()]
    if len(inside) == 1:
        return inside[0], []
    if len(inside) > 1:
        return None, inside
    close = difflib.get_close_matches(q, [e["title"].lower() for e in pool], n=3, cutoff=0.6)
    cands = [e for e in pool if e["title"].lower() in close]
    return (cands[0], []) if len(cands) == 1 else (None, cands)


def due(entries: list[dict], today: dt.date | None = None) -> list[dict]:
    today = today or _today()
    return [e for e in entries if not e.get("resolved") and e.get("review")
            and dt.date.fromisoformat(e["review"]) <= today]


def calibration(entries: list[dict]) -> dict:
    """{'n': int, 'brier': float|None, 'buckets': [(lo, hi, n, hit_rate, mean_conf)], 'bias': str}"""
    done = [e for e in entries if e.get("resolved") and isinstance(e.get("came_true"), bool)
            and isinstance(e.get("confidence"), int)]
    if not done:
        return {"n": 0, "brier": None, "buckets": [], "bias": ""}
    brier = sum((e["confidence"] / 100 - (1 if e["came_true"] else 0)) ** 2 for e in done) / len(done)
    buckets = []
    for lo in range(0, 100, 10):
        hi = lo + 9
        b = [e for e in done if lo <= _fold(e["confidence"]) <= hi]
        if b:
            hits = sum(1 for e in b if _fold_true(e)) / len(b)
            buckets.append((lo, hi, len(b), hits, sum(_fold(e["confidence"]) for e in b) / len(b) / 100))
    gap = sum(n * (mean - hit) for _, _, n, hit, mean in buckets) / len(done)
    bias = ""
    if len(done) >= 5:
        if gap > 0.08:
            bias = "overconfident"
        elif gap < -0.08:
            bias = "underconfident"
        else:
            bias = "well calibrated"
    return {"n": len(done), "brier": round(brier, 3), "buckets": buckets, "bias": bias}


def _fold(conf: int) -> int:
    """A 30 % claim is a 70 % claim that it won't happen: fold everything to 50-99."""
    return conf if conf >= 50 else 100 - conf


def _fold_true(e: dict) -> bool:
    return e["came_true"] if e["confidence"] >= 50 else not e["came_true"]


def calibration_text(entries: list[dict]) -> str:
    c = calibration(entries)
    if not c["n"]:
        return "No resolved predictions yet. Give each decision a confidence and resolve it when the date comes."
    lines = [f"{c['n']} resolved, Brier score {c['brier']} (0 perfect, 0.25 a coin flip)."]
    for lo, hi, n, hit, mean in c["buckets"]:
        lines.append(f"  said {lo}-{hi}%: right {round(hit * 100)}% of the time ({n})")
    if c["bias"]:
        lines.append(f"Overall: {c['bias']}.")
    else:
        lines.append("Resolve at least 5 to see a trend.")
    return "\n".join(lines)


def _fmt(e: dict) -> str:
    bits = [f"• {e['title']}"]
    if e.get("choice"):
        bits.append(f"chose {e['choice']}")
    if e.get("claim"):
        bits.append(f"expect: {e['claim']}")
    if e.get("confidence") is not None:
        bits.append(f"{e['confidence']}%")
    if e.get("resolved"):
        verdict = {True: "came true", False: "didn't"}.get(e.get("came_true"), "resolved")
        bits.append(f"→ {verdict}" + (f": {e['outcome']}" if e.get("outcome") else ""))
    elif e.get("review"):
        bits.append(f"review {e['review']}")
    return " · ".join(bits)


def briefing_lines(today: dt.date | None = None) -> list[str]:
    try:
        d = due(store.load(FILE, EMPTY)["entries"], today)
    except Exception:
        return []
    if not d:
        return []
    names = ", ".join(e["title"] for e in d[:3])
    more = f" and {len(d) - 3} more" if len(d) > 3 else ""
    return [f"Decision review due: {names}{more}. Say how it turned out."]


PLUGIN = {
    "name": "decision_journal",
    "description": (
        "Decision and prediction journal with calibration. Use when the user makes or mentions a big decision "
        "('log a decision', 'I've decided to…'), makes a prediction with a probability, asks what decisions "
        "are due for review, says how one turned out, or asks how calibrated/accurate their predictions are. "
        "Actions: decide (title, choice, options, reasons, expect, confidence 1-99, review date), predict "
        "(claim, confidence, review), due, resolve (title, came_true true/false, outcome, lesson), "
        "calibration, list, remove. Review accepts YYYY-MM-DD or 'in 3 months', 'September'; default 90 days."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "decide | predict | due | resolve | calibration | list | remove"},
            "title": {"type": "STRING", "description": "Short name of the decision, e.g. 'summer internship'"},
            "choice": {"type": "STRING", "description": "decide: what was chosen"},
            "options": {"type": "STRING", "description": "decide: the options considered, comma separated"},
            "reasons": {"type": "STRING", "description": "decide: why, in the user's words"},
            "claim": {"type": "STRING", "description": "predict/decide: what is expected to happen"},
            "expect": {"type": "STRING", "description": "Same as claim"},
            "confidence": {"type": "STRING", "description": "Probability the claim comes true, 1-99 (percent)"},
            "review": {"type": "STRING", "description": "When to look back: YYYY-MM-DD, 'in 3 months', 'September'"},
            "came_true": {"type": "STRING", "description": "resolve: true or false"},
            "outcome": {"type": "STRING", "description": "resolve: what actually happened"},
            "lesson": {"type": "STRING", "description": "resolve: what to do differently next time"},
        },
        "required": ["action"],
    },
}


def _new(p: dict, kind: str) -> tuple[dict | None, str | None]:
    claim = str(p.get("claim") or p.get("expect") or "").strip()
    title = str(p.get("title") or "").strip() or claim[:60]
    if not title:
        return None, "What's the decision or prediction?"
    if kind == "prediction" and not claim:
        claim = title
    review_txt = str(p.get("review") or "").strip()
    review = parse_review(review_txt) if review_txt else _today() + dt.timedelta(days=DEFAULT_REVIEW_DAYS)
    if review is None:
        return None, f"When should I ask you how it went? I didn't understand '{review_txt}'."
    entry = {
        "id": uuid.uuid4().hex[:8], "kind": kind, "title": title, "made": _today().isoformat(),
        "review": review.isoformat(), "resolved": False,
    }
    for k in ("choice", "reasons"):
        if str(p.get(k) or "").strip():
            entry[k] = str(p[k]).strip()
    if str(p.get("options") or "").strip():
        entry["options"] = [o.strip() for o in re.split(r",|\bor\b|\bvs\.?\b", str(p["options"])) if o.strip()]
    if claim:
        entry["claim"] = claim
    conf = parse_confidence(p.get("confidence"))
    if conf is not None:
        entry["confidence"] = conf
    return entry, None


def _pick(p: dict, action: str, open_only: bool) -> tuple[dict | None, str | None]:
    data = store.load(FILE, EMPTY)
    e, cands = match(p.get("title") or p.get("claim") or "", data["entries"], open_only)
    if e:
        return e, None
    if cands:
        return None, outcome.ask(action, "Which one: " + "; ".join(c["title"] for c in cands) + "?")
    return None, outcome.failed(action, "no matching decision or prediction",
                                open=[x["title"] for x in data["entries"] if not x.get("resolved")][-8:])


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "").strip().lower()
    try:
        if action in ("decide", "predict", "add", "log"):
            kind = "prediction" if action == "predict" else "decision"
            entry, question = _new(p, kind)
            if question:
                return outcome.ask(f"log {kind}", question)
            with store.lock():
                data = store.load(FILE, EMPTY)
                data["entries"].append(entry)
                store.save(FILE, data)
            extra = {} if "confidence" in entry else {"tip": "add a confidence (%) so calibration can be measured"}
            return outcome.done(f"logged {kind}", title=entry["title"], review=entry["review"],
                                confidence=entry.get("confidence"), **extra)

        if action == "due":
            d = due(store.load(FILE, EMPTY)["entries"])
            if not d:
                return outcome.done("checked reviews", due=0)
            text = "\n".join(_fmt(e) for e in d)
            store.show(player, "DECISIONS TO REVIEW", text)
            return outcome.done("listed due reviews", due=len(d), entries=text)

        if action == "resolve":
            came = _bool(p.get("came_true"))
            with store.lock():
                e, err = _pick(p, "resolve", open_only=True)
                if err:
                    return err
                if came is None and e.get("claim"):
                    return outcome.ask("resolve", f"Did it come true: {e['claim']}?")
                data = store.load(FILE, EMPTY)
                for x in data["entries"]:
                    if x["id"] == e["id"]:
                        x.update(resolved=True, resolved_on=_today().isoformat())
                        if came is not None:
                            x["came_true"] = came
                        for k in ("outcome", "lesson"):
                            if str(p.get(k) or "").strip():
                                x[k] = str(p[k]).strip()
                        e = x
                store.save(FILE, data)
            c = calibration(data["entries"])
            return outcome.done("resolved", title=e["title"], came_true=e.get("came_true"),
                                reasons_at_the_time=e.get("reasons"), resolved_total=c["n"], brier=c["brier"])

        if action == "calibration":
            text = calibration_text(store.load(FILE, EMPTY)["entries"])
            store.show(player, "CALIBRATION", text)
            return outcome.done("calibration", report=text)

        if action == "list":
            entries = store.load(FILE, EMPTY)["entries"]
            if not entries:
                return outcome.done("listed decisions", count=0)
            open_ = [e for e in entries if not e.get("resolved")]
            closed = [e for e in entries if e.get("resolved")][-10:]
            text = ("OPEN\n" + "\n".join(_fmt(e) for e in open_) if open_ else "") + \
                   ("\n\nRESOLVED\n" + "\n".join(_fmt(e) for e in closed) if closed else "")
            store.show(player, "DECISION JOURNAL", text.strip())
            return outcome.done("listed decisions", open=len(open_), resolved=len(closed), entries=text.strip())

        if action == "remove":
            with store.lock():
                e, err = _pick(p, "remove", open_only=False)
                if err:
                    return err
                data = store.load(FILE, EMPTY)
                data["entries"] = [x for x in data["entries"] if x["id"] != e["id"]]
                store.save(FILE, data)
            return outcome.done("removed", title=e["title"])

        return outcome.failed(action or "decision journal", "unknown action",
                              actions="decide predict due resolve calibration list remove")
    except Exception as e:
        return outcome.failed(action or "decision journal", f"{type(e).__name__}: {e}")
