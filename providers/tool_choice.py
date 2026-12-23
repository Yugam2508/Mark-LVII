"""
providers/tool_choice.py — which abilities a small model is offered for THIS request, and
putting right the calls it gets slightly wrong.

THE PROBLEM, MEASURED (Dec 2026)
    A local model gets a budget of 14 tools (providers/schema.py). With 188 tools installed
    that budget was filled once, in a fixed order, so the same 11 were offered for every
    request and the other 177 could not be reached at all: "add milk to my shopping list"
    had no shopping list tool. The system prompt meanwhile described all 188.

WHAT HAPPENS NOW
    A few everyday tools are always offered. The rest of the budget goes to the tools whose
    own names and descriptions match the user's words. What was picked stays until something
    else needs the room, so a follow-up still has its tool, and most turns send exactly the
    same tools as the last. That matters: a local server keeps what it has already read, and
    reads the whole prompt again when the tool list at its start changes.

    If the match was wrong, the model can ask: `more_tools(need=...)` is answered here,
    without leaving the engine.

REPAIR
    Small models write `volumeUp` for `volume_up`, `app` for `app_name`, "30" for 30. Those
    have one possible meaning and are corrected. Anything with two is never guessed: the
    model is told what was wrong and tries again (enable/disable are one typo apart).
"""
from __future__ import annotations

import ast
import json
import math
import re
from typing import Any, Iterable, Optional

from . import schema

MORE = "more_tools"

# Always offered, most useful first.
BASE = ("open_app", "computer_settings", "web_search", "reminder", "save_memory", "recall_memory")

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset("""a about above add all already also am an and another any anything are as ask asked asks at be been before
    but by can could did do does doing done else every for from get gets give go goes had has have he her here him his how i if in
    into is it its itself jarvis just let like make makes me more my need needs new no not now of off ok okay on once one only or
    other our out over please put run said say says see set she so some something tell tells than that the their them then there
    these they thing things this those to too turn up us use used user uses using want wants was we were what when where which
    who why will with work works would yes you your action list show start stop""".split())

# Words people say that the declarations do not. Only where a plain match was seen to fail.
_SAID = {
    "groceries": "shopping", "grocery": "shopping", "song": "music", "songs": "music", "track": "music",
    "email": "gmail", "emails": "gmail", "mail": "gmail", "inbox": "gmail", "meeting": "calendar",
    "meetings": "calendar", "appointment": "calendar", "event": "calendar", "aircon": "ac", "ac": "aircon",
    "text": "message", "whatsapp": "whatsapp", "task": "todo", "tasks": "todo", "alarm": "reminder",
    "timer": "reminder", "louder": "volume", "quieter": "volume", "wifi": "network", "internet": "network",
    "rain": "weather", "forecast": "weather", "umbrella": "weather", "spent": "money", "expense": "money",
    "slow": "system", "cpu": "system", "ram": "system", "gpu": "system", "slept": "sleep",
}


# Requests whose words point somewhere else. (pattern, tool)
_HINTS = [(re.compile(p, re.I), n) for p, n in (
    (r"\bto[- ]?dos?\b(?! (?:with|about))|\bmy tasks\b", "todo_list"),
    (r"\b(?:lights?|lamps?|smart plug|socket)\b", "home_assistant"),
    (r"\bwhere (?:did i|have i) (?:put|leave|left|keep)", "where_is"),
    (r"\b(?:find|where(?:'s| is| are)|locate)\b.*\b(?:files?|folder|pdf|docx?|document|spreadsheet)\b", "file_finder"),
    (r"\b(?:in|do|does|did|search|check) my\b.*\b(?:notes|files|documents|papers|pdfs)\b|\bwhat (?:do|does|did) my\b.*\bsay\b",
     "knowledge_base"),
    (r"\b(?:summari[sz]e|read|translate|extract)\b.*\b(?:files?|pdf|docx?|document|spreadsheet)\b", "file_processor"),
    (r"\b(?:play|pause|skip|next|previous|resume)\b.*\b(?:song|music|track|video)\b", "media_sessions"),
    (r"\b(?:stop|start) listening\b|\bspeak (?:slower|faster|louder)", "voice_control"),
    (r"\b(?:note|write|jot) (?:this |that |it )?down\b|\bmake a note\b", "notes"),
    (r"\d\s*(?:[-+*/x×÷^]|times|plus|minus|divided by|percent of|% of)\s*\d|\bconvert\b", "physics_calc"),
)]


def _stem(w: str) -> str:
    for end in ("ings", "ing", "ies", "es", "ed", "s"):
        if w.endswith(end) and len(w) - len(end) >= 3:
            return w[:-len(end)] + ("y" if end == "ies" else "")
    return w


def _words(text: str) -> list[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text or ""))
    return [w for w in _WORD.findall(text.lower()) if len(w) > 1]


def _name(d: Any) -> str:
    return str((d.get("name") if isinstance(d, dict) else getattr(d, "name", "")) or "")


def more_tools_declaration() -> dict:
    return {"name": MORE,
            "description": "None of your tools fits the request? Say what you need in a few words and more tools are offered.",
            "parameters": {"type": "OBJECT",
                           "properties": {"need": {"type": "STRING", "description": "e.g. 'track my sleep'"}},
                           "required": ["need"]}}


class Picker:
    """The tools offered to one small model, over one conversation."""

    def __init__(self, decls: Iterable[Any], max_tools: Optional[int], max_chars: Optional[int]):
        self.all = [d for d in decls if _name(d)]
        self.by_name = {_name(d): d for d in self.all}
        self.max_tools = max(3, int(max_tools or 14))
        self.max_chars = int(max_chars or 0) or 10 ** 9
        self._index()
        self._more = more_tools_declaration()
        room = self.max_chars - self._cost(self._more)
        self.base: list[str] = []
        for n in BASE:
            # Half at most: the other half is what makes this worth having.
            if n in self.by_name and len(self.base) < max(2, self.max_tools // 2) \
                    and self._used(self.base + [n]) <= room // 2:
                self.base.append(n)
        self.extra: list[str] = []              # in the order they are sent
        self._recent: list[str] = []            # the same ones, least recently wanted first

    # ── what a request is about ──────────────────────────────────────────────
    def _index(self) -> None:
        self._terms: dict[str, dict[str, float]] = {}
        seen: dict[str, int] = {}
        for d in self.all:
            name, desc, params = schema._parts(d)
            brief = str(d.get("brief") or "") if isinstance(d, dict) else ""
            t: dict[str, float] = {}

            def add(text: str, weight: float) -> None:
                for w in _words(text):
                    if w not in _STOP:
                        s = _stem(w)
                        t[s] = max(t.get(s, 0.0), weight)
            for v in (params.get("properties") or {}).values():
                if isinstance(v, dict):
                    add(" ".join(str(e) for e in v.get("enum") or ()), 1.0)
                    add(v.get("description") or "", 0.5)
            add(desc, 1.0)
            add(brief, 1.6)
            add(name, 3.0)
            self._terms[name] = t
            for w in t:
                seen[w] = seen.get(w, 0) + 1
        n = max(1, len(self.all))
        # One word that a single tool uses, or several common ones.
        self._telling = 0.95 * math.log(1 + n)
        self._idf = {w: math.log(1 + n / c) for w, c in seen.items()}

    def rank(self, text: str) -> list[tuple[float, str]]:
        """(score, tool), best first, for the tools that share a telling word with `text`."""
        want: dict[str, float] = {}
        for w in _words(text):
            for form, weight in ((w, 1.0), (_SAID.get(w, ""), 1.0)):
                if form and form not in _STOP:
                    s = _stem(form)
                    want[s] = max(want.get(s, 0.0), weight)
        out = []
        for name, terms in self._terms.items():
            score = sum(terms[w] * k * self._idf[w] for w, k in want.items() if w in terms)
            if score > 0:
                out.append((round(score, 3), name))
        return sorted(out, key=lambda p: (-p[0], p[1]))

    # ── the set ──────────────────────────────────────────────────────────────
    @staticmethod
    def _cost(d: Any) -> int:
        return schema.payload_size([schema.compact(d)])

    def _used(self, names: Iterable[str]) -> int:
        return sum(self._cost(self.by_name[n]) for n in names)

    def names(self) -> list[str]:
        return self.base + self.extra

    def tools(self) -> list[Any]:
        """Base first and always in the same order, so a change reaches as little as possible."""
        out = [schema.compact(self.by_name[n]) for n in self.names()]
        return out + [self._more] if len(self.all) > len(out) else out

    def want(self, names: Iterable[str]) -> bool:
        """Offer these too, letting go of what was wanted longest ago. True when the set changed."""
        for n in reversed([n for n in names if n in self.by_name and n not in self.base]):
            if n in self._recent:
                self._recent.remove(n)
            self._recent.append(n)
        slots = self.max_tools - len(self.base) - 1
        room = self.max_chars - self._cost(self._more) - self._used(self.base)
        kept: list[str] = []
        for n in reversed(self._recent):
            if len(kept) < slots and (self._used(kept + [n]) <= room or not kept):
                kept.append(n)
        self._recent = kept[::-1]
        # What stays, stays where it was: a tool that only moved would have the model read
        # everything after it again.
        now = [n for n in self.extra if n in kept] + [n for n in self._recent if n not in self.extra]
        changed, self.extra = now != self.extra, now
        return changed

    def for_request(self, text: str, limit: int = 4) -> bool:
        """Make room for what the user just asked. A vague sentence changes nothing."""
        names = [n for rx, n in _HINTS if n in self.by_name and rx.search(text or "")]
        ranked = self.rank(text)
        best = ranked[0][0] if ranked else 0.0
        names += [n for s, n in ranked[:limit] if s >= max(self._telling, best * 0.5) and n not in names]
        return self.want(names[:limit]) if names else False


# ─────────────────────────────────────────────────────────────────────────────
#  Reading what the model wrote
# ─────────────────────────────────────────────────────────────────────────────
def lenient_json(raw: str) -> Optional[Any]:
    """JSON, or what was clearly meant as JSON. None when it cannot be told."""
    raw = (raw or "").strip()
    if not raw:
        return None
    tries = [raw]
    if "{" in raw:
        cut = raw[raw.find("{"):]
        tries.append(cut[:cut.rfind("}") + 1] or cut)
    for t in list(tries):
        tries.append(re.sub(r",\s*([}\]])", r"\1", t))             # {"a": 1,}
    for t in tries:
        try:
            return json.loads(t, strict=False)
        except ValueError:
            pass
    for t in tries:                                                 # {'a': True}
        try:
            v = ast.literal_eval(re.sub(r"\btrue\b", "True", re.sub(
                r"\bfalse\b", "False", re.sub(r"\bnull\b", "None", t))))
            if isinstance(v, (dict, list)):
                return v
        except Exception:
            pass
    t = tries[-1]                                                   # cut off before its end
    for close in ("}", '"}', "}}", '"}}', "]}"):
        try:
            return json.loads(t + close, strict=False)
        except ValueError:
            pass
    return None


def xml_calls(text: str) -> list[tuple[str, dict]]:
    """qwen3.5 and qwen3-coder: <function=open_app><parameter=app_name>Chrome</parameter></function>"""
    out = []
    for m in re.finditer(r"<function=([\w.\-]+)>(.*?)(?=</function>|<function=|\Z)", text, re.S):
        args = {k: v.strip("\r\n") for k, v in
                re.findall(r"<parameter=([\w.\-]+)>(.*?)(?=</parameter>|<parameter=|\Z)", m[2], re.S)}
        if not args:
            got = lenient_json(m[2])
            args = got if isinstance(got, dict) else {}
        out.append((m[1], args))
    return out


def _key(word: Any) -> tuple:
    """`volumeUp`, "volume up" and `up_volume` are the same words."""
    return tuple(sorted(_words(word)))


def _same(word: Any, options: Iterable[Any]) -> Optional[Any]:
    """The one option written with the same words, or None."""
    options = list(options)
    if word in options:
        return word
    low = str(word).strip().lower()
    hits = [o for o in options if str(o).lower() == low] or \
           [o for o in options if _key(o) and _key(o) == _key(word)]
    return hits[0] if len(hits) == 1 else None


def _coerce(value: Any, spec: dict) -> tuple[Any, str]:
    """(value as the declaration wants it, what is wrong with it)."""
    kind = str(spec.get("type") or "").lower()
    if kind in ("integer", "number") and isinstance(value, str):
        m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*%?\s*", value)
        if not m:
            return value, f"must be a number, not {value[:40]!r}"
        value = float(m[1])
    if kind == "integer" and isinstance(value, float) and value.is_integer():
        value = int(value)
    elif kind == "number" and isinstance(value, float) and value.is_integer():
        value = int(value)
    elif kind == "boolean" and isinstance(value, str):
        low = value.strip().lower()
        if low not in ("true", "false", "yes", "no", "1", "0"):
            return value, "must be true or false"
        value = low in ("true", "yes", "1")
    elif kind == "string" and isinstance(value, bool):
        value = "true" if value else "false"
    elif kind == "string" and isinstance(value, (int, float)):
        value = str(value)
    elif kind == "string" and isinstance(value, list) and all(isinstance(v, (str, int, float)) for v in value):
        value = ", ".join(str(v) for v in value)
    elif kind in ("array", "object") and isinstance(value, str):
        got = lenient_json(value) if value.strip()[:1] in ("[", "{") else None
        if isinstance(got, list if kind == "array" else dict):
            value = got
        elif kind == "array":
            value = [v.strip() for v in value.split(",") if v.strip()]
    choices = spec.get("enum")
    if choices and not isinstance(value, (list, dict)):
        hit = _same(value, choices)
        if hit is None:
            return value, f"must be one of: {', '.join(str(c) for c in choices)}"
        value = hit
    return value, ""


def repair(name: str, args: Any, decls: dict[str, Any]) -> tuple[str, dict, str]:
    """(tool, arguments, problem). With a problem nothing may run: it is for the model to read."""
    asked = str(name or "").strip().split(".")[-1]
    real = asked if asked in decls else _same(asked, decls)
    if real is None:
        words = set(_key(asked))
        near = [n for n in decls if words & set(_key(n))][:5]
        return asked, {}, (f"There is no tool called '{asked}'."
                           + (f" Did you mean: {', '.join(near)}?" if near else "")
                           + " Use one of your tools, or answer without one.")
    _, _, params = schema._parts(decls[real])
    props = params.get("properties") or {}
    args = dict(args) if isinstance(args, dict) else {}
    for wrap in ("arguments", "parameters", "args"):            # {"arguments": {...}} inside the arguments
        if len(args) == 1 and wrap in args and wrap not in props and isinstance(args[wrap], dict):
            args = dict(args[wrap])
    args = {k: v for k, v in args.items() if v is not None}
    if not props:
        return real, {}, ""

    fixed: dict[str, Any] = {k: v for k, v in args.items() if k in props}
    for k, v in args.items():
        if k in props:
            continue
        free = [p for p in props if p not in fixed]
        hit = _same(k, free)
        if hit is None:                                         # "app" for "app_name"
            part = [p for p in free if _key(k) and set(_key(k)) < set(_key(p))]
            hit = part[0] if len(part) == 1 else None
        if hit is not None:
            fixed[hit] = v
        else:
            fixed[k] = v                                        # the tool may know it; not ours to drop
    problems = []
    for k in list(fixed):
        if k in props:
            fixed[k], wrong = _coerce(fixed[k], props[k] or {})
            if wrong and fixed[k] == "" and k not in (params.get("required") or ()):
                del fixed[k]                                    # an optional field left blank
            elif wrong:
                problems.append(f"'{k}' {wrong}")
    missing = [r for r in params.get("required") or () if r in props and fixed.get(r) in (None, "")]
    if missing:
        problems.append("missing: " + ", ".join(missing))
    if problems:
        return real, fixed, (f"{real} has NOT run: {'; '.join(problems)}. Call it again with that corrected. "
                             f"If the user never said it, ask them.")
    return real, fixed, ""
