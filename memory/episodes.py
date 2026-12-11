"""
memory/episodes.py — remember each day's conversations as an episode, on every computer.

THE PROBLEM
    The word-for-word log (core/transcript.py) never leaves the PC it was said on, on
    purpose. So "when did we last talk about the internship?" asked on the laptop knew
    nothing of a long talk at the desktop, and "what did we talk about last Tuesday?" had
    only a one-line session summary to go on.

WHAT THIS DOES
    After each session (main.py, _save_session_summary) and once on first use, each day of
    the log is boiled down to an EPISODE: when the talking happened, how much was said, the
    topics and names that came up, and a few of the user's own key lines (short). Episodes
    live in long-term memory under the hidden category "episodes", one entry per day per
    computer ("2026-12-11@desk-pc"), so they sync, encrypted, like every other memory
    (plugins/device_sync.py merges entry by entry). The raw log still stays local.

        when("internship")  -> the days it came up, newest first, with the line it came up in
        recap("last tuesday") / recap("this week") -> what each day was about

    Episodes older than KEEP_DAYS are dropped, and each is capped, so the memory stays small.
    Lines removed by "forget X" are never in an episode, and forget() also drops episodes
    that mention the topic (memory/recall.py).
"""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter

from memory import memory_manager as mm

CATEGORY = "episodes"
KEEP_DAYS = 400
MAX_TOPICS = 12
MAX_HIGHLIGHTS = 4
HIGHLIGHT_CHARS = 140

_LINE = re.compile(r"^(\d\d:\d\d)\s+([^:]{1,40}):\s*(.*)$")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9'\-]+")
_STOP = set("""a about above after again against all also am an and any are as at be because been
before being below between both but by can could did do does doing done down during each few for
from further had has have having he her here hers herself him himself his how i if in into is it
its itself just let like me more most my myself no nor not now of off on once only or other our
ours out over own please same she should so some such than thank thanks that the their theirs them
then there these they this those through to too under until up very was we were what when where
which while who whom why will with would yes yeah you your yours yourself okay ok hey hi hello
jarvis sir want need know think get got going gonna make made tell told say said really one two
thing things something anything everything maybe sure right well good great today tomorrow
yesterday time day week still just much many way back look see go come take give put use""".split())
_CAP = re.compile(r"(?<![.!?]\s)(?<!^)\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})?)\b")
_TIME_WORDS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
               "january", "february", "march", "april", "may", "june", "july", "august",
               "september", "october", "november", "december", "i'm", "i've", "i'll", "i'd"}


def _device() -> str:
    try:
        from core import handoff
        return handoff.device_name()
    except Exception:
        import socket
        return socket.gethostname().lower()


def _parse(lines: list[str], assistant: str = "") -> list[tuple[str, bool, str]]:
    """(time, is_user, text) for each log line; skips forgotten and blank lines."""
    from memory.recall import FORGET_TAG
    out = []
    for raw in lines:
        if FORGET_TAG in raw:
            continue
        m = _LINE.match(raw.strip())
        if not m:
            continue
        who = m.group(2).strip().lower()
        out.append((m.group(1), who in ("you", "user"), m.group(3).strip()))
    return out


def topics_of(texts: list[str], limit: int = MAX_TOPICS) -> list[str]:
    """Names and content words that carry the day: proper names first, then frequent words."""
    names: Counter = Counter()
    words: Counter = Counter()
    for t in texts:
        for n in _CAP.findall(t):
            if n.lower() not in _STOP and n.lower() not in _TIME_WORDS:
                names[n] += 1
        for w in _WORD.findall(t.lower()):
            if len(w) > 3 and w not in _STOP and w not in _TIME_WORDS:
                words[w] += 1
    out: list[str] = []
    for n, _c in names.most_common():
        if len(out) >= limit // 2:
            break
        out.append(n)
    low = {o.lower() for o in out} | {p.lower() for o in out for p in o.split()}
    for w, c in words.most_common():
        if len(out) >= limit:
            break
        if c >= 2 and w not in low:
            out.append(w)
    return out


def _score_line(text: str, topics: list[str]) -> float:
    low = text.lower()
    hits = sum(1 for t in topics if t.lower() in low)
    return hits + min(len(text), 200) / 200 - (0.8 if text.endswith("?") and len(text) < 40 else 0)


def digest(lines: list[str]) -> dict | None:
    """One day's log lines -> {start, end, turns, topics, highlights}. None when empty."""
    rows = _parse(lines)
    if not rows:
        return None
    user = [t for _h, u, t in rows if u and len(t) > 3]
    topics = topics_of(user or [t for _h, _u, t in rows])
    ranked = sorted(user, key=lambda t: -_score_line(t, topics))
    highlights = []
    for t in ranked:
        short = t if len(t) <= HIGHLIGHT_CHARS else t[:HIGHLIGHT_CHARS - 1].rstrip() + "…"
        if short not in highlights:
            highlights.append(short)
        if len(highlights) >= MAX_HIGHLIGHTS:
            break
    # keep the chosen lines in the order they were said
    order = {t: i for i, t in enumerate(user)}
    highlights.sort(key=lambda s: order.get(s.rstrip("…"), min(
        (i for t, i in order.items() if t.startswith(s.rstrip("…"))), default=0)))
    return {"start": rows[0][0], "end": rows[-1][0], "turns": len(rows),
            "user_turns": len(user), "topics": topics, "highlights": highlights}


def _value(day: str, d: dict) -> str:
    """The searchable one-paragraph text of an episode (what is embedded and shown)."""
    parts = [f"{day} {d['start']}-{d['end']}, {d['turns']} lines"]
    if d.get("topics"):
        parts.append("topics: " + ", ".join(d["topics"]))
    if d.get("highlights"):
        parts.append("said: " + " | ".join(d["highlights"]))
    return "; ".join(parts)[:mm.MAX_VALUE_LENGTH * 2]


def record_day(day: dt.date | None = None) -> str | None:
    """Digest one day of THIS computer's log into memory. Returns the key written, or None."""
    day = day or dt.date.today()
    try:
        from core import transcript
        p = transcript._file(day)
        if not p.exists():
            return None
        lines = p.read_text(encoding="utf-8").splitlines()
    except Exception:
        return None
    d = digest(lines)
    if not d:
        return None
    key = f"{day.isoformat()}@{_device()}"
    entry = {"value": _value(day.isoformat(), d), "updated": dt.date.today().isoformat(),
             "day": day.isoformat(), "device": _device(), **d}
    with mm._rmw_lock:
        memory = mm.load_memory()
        eps = memory.setdefault(CATEGORY, {})
        old = eps.get(key)
        if isinstance(old, dict) and {k: v for k, v in old.items() if k != "updated"} == \
                {k: v for k, v in entry.items() if k != "updated"}:
            return key
        eps[key] = entry
        _prune(eps)
        mm.save_memory(memory)
    return key


def _prune(eps: dict) -> None:
    cutoff = (dt.date.today() - dt.timedelta(days=KEEP_DAYS)).isoformat()
    for k in [k for k, e in eps.items() if str(e.get("day", k[:10]) if isinstance(e, dict) else k[:10]) < cutoff]:
        del eps[k]


def backfill(max_days: int = 120) -> int:
    """Digest every logged day not yet in memory (first run, or after a gap)."""
    try:
        from core import transcript
        if not transcript.DIR.exists():
            return 0
        files = sorted(transcript.DIR.glob("????-??-??.md"))[-max_days:]
    except Exception:
        return 0
    have = set((mm.load_memory().get(CATEGORY) or {}).keys())
    dev = _device()
    n = 0
    for p in files:
        try:
            day = dt.date.fromisoformat(p.stem)
        except ValueError:
            continue
        if f"{day.isoformat()}@{dev}" in have and day != dt.date.today():
            continue
        if record_day(day):
            n += 1
    return n


def all_episodes() -> list[dict]:
    """Every episode from every computer, newest first."""
    out = []
    for key, e in (mm.load_memory().get(CATEGORY) or {}).items():
        if isinstance(e, dict) and e.get("value"):
            out.append({"key": key, "day": e.get("day") or key[:10],
                        "device": e.get("device") or key.partition("@")[2], **e})
    out.sort(key=lambda e: (e["day"], e.get("end", "")), reverse=True)
    return out


# ── questions ─────────────────────────────────────────────────────────────────
_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def parse_range(when: str, today: dt.date | None = None) -> tuple[dt.date, dt.date]:
    """'today', 'yesterday', 'last tuesday', 'this week', 'last week', 'this month',
    'N days ago', 'last N days', 'YYYY-MM-DD' -> (first, last) inclusive."""
    today = today or dt.date.today()
    w = (when or "today").strip().lower()
    if w in ("", "today"):
        return today, today
    if w == "yesterday":
        d = today - dt.timedelta(days=1)
        return d, d
    m = re.fullmatch(r"(\d+)\s*days?\s*ago", w)
    if m:
        d = today - dt.timedelta(days=int(m.group(1)))
        return d, d
    m = re.fullmatch(r"(?:last|past)\s+(\d+)\s*days?", w)
    if m:
        return today - dt.timedelta(days=int(m.group(1)) - 1), today
    if w == "this week":
        return today - dt.timedelta(days=today.weekday()), today
    if w == "last week":
        start = today - dt.timedelta(days=today.weekday() + 7)
        return start, start + dt.timedelta(days=6)
    if w == "this month":
        return today.replace(day=1), today
    if w == "last month":
        end = today.replace(day=1) - dt.timedelta(days=1)
        return end.replace(day=1), end
    m = re.fullmatch(r"(?:last\s+|on\s+)?(" + "|".join(_DAYS) + r")", w)
    if m:
        back = (today.weekday() - _DAYS.index(m.group(1))) % 7 or 7
        d = today - dt.timedelta(days=back)
        return d, d
    d = dt.date.fromisoformat(w)
    return d, d


def recap(when: str = "today") -> dict:
    """Episodes and session summaries for a day or range."""
    first, last = parse_range(when)
    lo, hi = first.isoformat(), last.isoformat()
    eps = [e for e in all_episodes() if lo <= e["day"] <= hi]
    sessions = [s for s in (mm.load_memory().get("sessions") or [])
                if isinstance(s, dict) and lo <= str(s.get("date", ""))[:10] <= hi]
    return {"from": lo, "to": hi, "episodes": eps, "sessions": sessions}


def when(topic: str, limit: int = 6) -> list[dict]:
    """The days `topic` came up, newest first: [{day, device, line, score}].

    Searches every computer's episodes (synced) by meaning, and THIS computer's full log for
    the exact line it was said in."""
    from memory import recall
    words = recall._content_words(topic)
    if not words:
        return []
    hits: dict[str, dict] = {}
    eps = all_episodes()
    if eps:
        texts = [e["value"] for e in eps]
        try:
            from memory import semantic
            rel = semantic.similarities(topic, texts, max_new=200)
        except Exception:
            rel = [0.0] * len(texts)
        for e, r in zip(eps, rel):
            low = e["value"].lower()
            lex = sum(1 for w in words if w[:max(4, len(w) - 2)] in low) / len(words)
            score = lex + float(r)
            if lex >= 0.5 or r >= 0.35:
                line = next((h for h in e.get("highlights", [])
                             if any(w[:max(4, len(w) - 2)] in h.lower() for w in words)), "")
                cur = hits.get(e["day"])
                if not cur or score > cur["score"]:
                    hits[e["day"]] = {"day": e["day"], "device": e["device"], "line": line,
                                      "score": round(score, 2)}
    try:   # the local log has the exact words, including days not digested yet
        for row in recall.about(topic, days=KEEP_DAYS, limit=12)["said"]:
            day, _, line = row.partition(" ")
            cur = hits.get(day)
            if not cur:
                hits[day] = {"day": day, "device": _device(), "line": line, "score": 1.0}
            elif not cur["line"]:
                cur["line"] = line
    except Exception:
        pass
    out = sorted(hits.values(), key=lambda h: h["day"], reverse=True)
    return out[:limit]


def forget_matching(words: list[str]) -> int:
    """Drop episodes that mention any of these topic words (forget on request)."""
    from memory.recall import _mentions
    if not words:
        return 0
    with mm._rmw_lock:
        memory = mm.load_memory()
        eps = memory.get(CATEGORY) or {}
        gone = [k for k, e in eps.items() if isinstance(e, dict) and _mentions(e.get("value", ""), words)]
        for k in gone:
            del eps[k]
        if gone:
            mm.save_memory(memory)
    return len(gone)
