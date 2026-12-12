"""
plugins/grade_tracker.py — university courses, weighted assessments, grades and GPA.

    "Add Quantum Mechanics, 6 credits, I'm aiming for 75"
        action=add_course course="Quantum Mechanics" credits=6 target=75
    "QM has a midterm worth 30 percent on 20 January"
        action=add_assessment course=QM assessment=midterm weight=30 due=2027-01-20
    "Problem sets are 20 percent, the final is 50"
        action=add_assessment course="quantum" assessment="problem sets" weight=20   (then final, 50)
    "I got 72 out of 100 on the quantum midterm"
        action=score course=quantum assessment=midterm score="72/100"
    "Got 18/20 on the stat mech quiz, it was worth 10%"
        action=score course="stat mech" assessment=quiz score="18/20" weight=10
    "How am I doing in quantum?"                     action=status course=quantum
    "How are my grades?"                             action=status
    "What do I need on the final to get 80?"         action=needed course=quantum target=80
    "What's my GPA?"                                 action=gpa
    "Use A from 85 as 4.0, B from 70 as 3.0, C 55 2.0, F 0 0"
        action=set_scale scale="85 A 4.0; 70 B 3.0; 55 C 2.0; 0 F 0"
    "Drop the quiz from stat mech"                   action=remove course="stat mech" assessment=quiz
    "Remove the electronics course"                  action=remove course=electronics

All maths is in percent. A course's CURRENT average is the weighted average of
the graded work only; SECURED is what is already banked if every remaining
assessment scored zero; MAXIMUM is what is reachable with full marks on the
rest. Weights are taken as given and the course is normalised by their sum,
so weights that do not add up to 100 still work — they are flagged politely,
never rejected (the final may simply not be added yet).

GPA is the credit-weighted average of each course's current average (courses
with no graded work are left out; a course without credits counts as 1), and
its letter / 4.0-scale value comes from a small table kept in the file under
"scale" — edit it there or with action=set_scale.

Briefing: one line naming an assessment due today or tomorrow, otherwise
nothing.

Kept in "JARVIS Life/Grades.json" beside the life profile.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Grades.json"
DEFAULT_SCALE = [
    [90, "A", 4.0], [85, "A-", 3.7], [80, "B+", 3.3], [75, "B", 3.0], [70, "B-", 2.7],
    [65, "C+", 2.3], [60, "C", 2.0], [55, "C-", 1.7], [50, "D", 1.0], [0, "F", 0.0],
]
EMPTY = {"courses": [], "scale": DEFAULT_SCALE}

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _today() -> dt.date:
    return dt.date.today()


# ─────────────────────────────────────────────────────────────────────────────
#  Parsing
# ─────────────────────────────────────────────────────────────────────────────
def parse_date(text, today: dt.date | None = None) -> dt.date | None:
    """'2027-01-20', '20 January 2027', 'Jan 20', '20/01/2027' (day first), 'today', 'tomorrow',
    'friday' (the next one), 'in 5 days'. None when unrecognised."""
    today = today or _today()
    s = str(text or "").strip().lower()
    if not s:
        return None
    if s == "today":
        return today
    if s == "tomorrow":
        return today + dt.timedelta(days=1)
    m = re.fullmatch(r"in (\d+) days?", s)
    if m:
        return today + dt.timedelta(days=int(m.group(1)))
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", s)
    if m:
        d, mo, y = map(int, m.groups())
        y += 2000 if y < 100 else 0
        try:
            return dt.date(y, mo, d)
        except ValueError:
            return None
    words = re.findall(r"[a-z]+", s)
    mon = next((_MONTHS[w[:3]] for w in words if w[:3] in _MONTHS and w not in ("mar",) or w == "march"), None)
    nums = [int(n) for n in re.findall(r"\d+", s)]
    year = next((n for n in nums if n > 31), None)
    day = next((n for n in nums if 1 <= n <= 31), None)
    if mon:
        y = year or today.year
        try:
            d = dt.date(y, mon, day or 1)
        except ValueError:
            return None
        if not year and d < today - dt.timedelta(days=60):
            d = d.replace(year=y + 1)
        return d
    s2 = re.sub(r"^(next|this|on)\s+", "", s)
    for i, dname in enumerate(_DAYS):
        if s2.startswith(dname):
            ahead = (i - today.weekday()) % 7 or 7
            return today + dt.timedelta(days=ahead)
    return None


def parse_score(text, weight: float | None = None) -> float | None:
    """'72/100', '72 out of 100', '72%', '72' → percent (0..100+ allowed for bonus). None when unreadable.

    A bare number is a percent. '18/20' is 90."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text) if text >= 0 else None
    s = str(text or "").strip().lower().replace(",", ".")
    if not s:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:/|out of|of)\s*(\d+(?:\.\d+)?)", s)
    if m:
        got, out_of = float(m.group(1)), float(m.group(2))
        return round(got / out_of * 100, 2) if out_of > 0 else None
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if m:
        return float(m.group(1))
    return None


def parse_number(value) -> float | None:
    """30, '30', '30%', '30 percent' → 30.0; None when empty or unreadable."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(value))
    return float(m.group(0).replace(",", ".")) if m else None


def parse_scale(text) -> list | None:
    """'85 A 4.0; 70 B 3.0; 0 F 0' → [[85, 'A', 4.0], [70, 'B', 3.0], [0, 'F', 0.0]], highest first."""
    rows = []
    for part in re.split(r"[;\n]+|,(?=\s*\d)", str(text or "")):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(?:([A-Za-z][A-Za-z+\-]{0,3})\s*(?:from|>=|=|:)?\s*(\d+(?:\.\d+)?)%?"
                         r"|(\d+(?:\.\d+)?)%?\s*(?:=|:)?\s*([A-Za-z][A-Za-z+\-]{0,3}))"
                         r"\s*(?:=|:|as|->)?\s*(\d(?:\.\d+)?)?", part)
        if not m:
            return None
        letter = m.group(1) or m.group(4)
        cut = float(m.group(2) or m.group(3))
        pts = float(m.group(5)) if m.group(5) is not None else None
        rows.append([cut, letter.upper(), pts])
    if not rows:
        return None
    rows.sort(key=lambda r: -r[0])
    if rows[-1][0] > 0:
        rows.append([0, "F", 0.0])
    return rows


def _clean(name) -> str:
    n = re.sub(r"\s+", " ", str(name or "").strip())
    n = re.sub(r"^(my|the|a|an)\s+", "", n, flags=re.I)
    return n.strip(" .!?")[:60]


# ─────────────────────────────────────────────────────────────────────────────
#  Matching
# ─────────────────────────────────────────────────────────────────────────────
def _initials(name: str) -> str:
    return "".join(w[0] for w in re.findall(r"[A-Za-z]+", name)).lower()


def match(name, rows: list[dict], key: str = "name") -> tuple[dict | None, list[dict]]:
    """(row, []) when one fits; (None, candidates) when several do, or (None, []) when none.
    Exact, initials ('QM'), contained, then difflib."""
    q = _clean(name).lower()
    if not q or not rows:
        return None, []
    exact = [r for r in rows if r[key].lower() == q]
    if exact:
        return exact[0], []
    inits = [r for r in rows if len(q) >= 2 and " " not in q and _initials(r[key]) == q]
    if len(inits) == 1:
        return inits[0], []
    inside = [r for r in rows if q in r[key].lower() or (len(r[key]) >= 3 and r[key].lower() in q)]
    if len(inside) == 1:
        return inside[0], []
    if inside:
        return None, inside
    words = [r for r in rows if any(w.startswith(q[:4]) for w in r[key].lower().split()) and len(q) >= 4]
    if len(words) == 1:
        return words[0], []
    close = difflib.get_close_matches(q, [r[key].lower() for r in rows], n=3, cutoff=0.6)
    c = [r for r in rows if r[key].lower() in close]
    return (c[0], []) if len(c) == 1 else (None, c)


# ─────────────────────────────────────────────────────────────────────────────
#  Maths
# ─────────────────────────────────────────────────────────────────────────────
def summary(course: dict) -> dict:
    """Weights, what is graded, current average, secured and maximum (all percent)."""
    items = course.get("assessments", [])
    total_w = sum(float(a.get("weight") or 0) for a in items)
    graded = [a for a in items if a.get("score") is not None]
    graded_w = sum(float(a.get("weight") or 0) for a in graded)
    earned = sum(float(a["score"]) * float(a.get("weight") or 0) / 100 for a in graded)
    rem_w = total_w - graded_w
    out = {"total_weight": round(total_w, 2), "graded_weight": round(graded_w, 2),
           "remaining_weight": round(rem_w, 2), "earned": earned,
           "current": round(earned / graded_w * 100, 1) if graded_w > 0 else None,
           "graded_share": round(graded_w / total_w * 100) if total_w > 0 else 0,
           "secured": round(earned / total_w * 100, 1) if total_w > 0 else None,
           "maximum": round((earned + rem_w) / total_w * 100, 1) if total_w > 0 else None}
    return out


def needed(course: dict, target: float) -> dict:
    """Average needed on the remaining assessments to finish at `target` percent.

    state: 'secured' (already guaranteed), 'impossible', 'possible', 'finished_met',
    'finished_missed', 'no_weights'."""
    s = summary(course)
    total_w, rem_w, earned = s["total_weight"], s["remaining_weight"], s["earned"]
    if total_w <= 0:
        return {"state": "no_weights"}
    final_now = earned / total_w * 100
    if rem_w <= 1e-9:
        return {"state": "finished_met" if final_now >= target - 1e-9 else "finished_missed",
                "final": round(final_now, 1)}
    x = (target * total_w / 100 - earned) * 100 / rem_w
    if x <= 0:
        return {"state": "secured", "needed": 0.0, "secured": s["secured"]}
    if x > 100 + 1e-9:
        return {"state": "impossible", "needed": round(x, 1), "maximum": s["maximum"]}
    return {"state": "possible", "needed": round(x, 1), "remaining_weight": round(rem_w, 2)}


def letter(pct: float | None, scale: list) -> tuple[str | None, float | None]:
    if pct is None:
        return None, None
    try:
        for cut, let, pts in sorted(scale, key=lambda r: -float(r[0])):
            if pct >= float(cut) - 1e-9:
                return str(let), (float(pts) if pts is not None else None)
    except Exception:
        pass
    return None, None


def gpa(courses: list[dict], scale: list) -> dict:
    """Credit-weighted average percent, and credit-weighted points on the scale."""
    tot_c = tot_pct = 0.0
    pts_c = tot_pts = 0.0
    used = []
    for c in courses:
        cur = summary(c)["current"]
        if cur is None:
            continue
        cr = float(c.get("credits") or 1)
        tot_c += cr
        tot_pct += cur * cr
        let, pts = letter(cur, scale)
        if pts is not None:
            pts_c += cr
            tot_pts += pts * cr
        used.append(c["name"])
    if not tot_c:
        return {"courses": 0}
    avg = tot_pct / tot_c
    return {"courses": len(used), "average": round(avg, 1), "letter": letter(avg, scale)[0],
            "gpa": round(tot_pts / pts_c, 2) if pts_c else None, "credits": round(tot_c, 2)}


def _weight_note(s: dict) -> str | None:
    tw = s["total_weight"]
    if tw <= 0 or abs(tw - 100) < 0.01:
        return None
    if tw < 100:
        return f"weights add up to {tw:g}%, not 100 — maybe an assessment is missing; results are scaled to {tw:g}"
    return f"weights add up to {tw:g}%, more than 100 — results are scaled to {tw:g}"


def _course_text(c: dict, scale: list, today: dt.date | None = None) -> str:
    today = today or _today()
    s = summary(c)
    head = c["name"]
    if c.get("credits"):
        head += f" ({c['credits']:g} cr)"
    if s["current"] is None:
        head += ": nothing graded yet"
    else:
        let = letter(s["current"], scale)[0]
        head += (f": {s['current']:g}%" + (f" ({let})" if let else "") +
                 f", {s['graded_share']}% of the course graded, secured {s['secured']:g}%, max {s['maximum']:g}%")
    if c.get("target") is not None:
        head += f", target {c['target']:g}%"
    lines = [head]
    for a in c.get("assessments", []):
        bit = f"  • {a['name']} {float(a.get('weight') or 0):g}%"
        if a.get("score") is not None:
            bit += f": {a['score']:g}%" + (f" ({a['raw']})" if a.get("raw") and "%" not in a["raw"] else "")
        elif a.get("due"):
            try:
                n = (dt.date.fromisoformat(a["due"]) - today).days
                bit += f", due {a['due']}" + (" (today)" if n == 0 else " (tomorrow)" if n == 1 else
                                              " (past)" if n < 0 else f" (in {n} days)")
            except ValueError:
                pass
        lines.append(bit)
    note = _weight_note(s)
    if note:
        lines.append("  ! " + note)
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
#  Briefing
# ─────────────────────────────────────────────────────────────────────────────
def briefing_lines(today: dt.date | None = None) -> list[str]:
    """At most one line: ungraded assessments due today or tomorrow; [] otherwise."""
    try:
        today = today or _today()
        data = store.load(FILE, EMPTY)
        hits = []
        for c in data.get("courses", []):
            for a in c.get("assessments", []):
                if a.get("score") is not None or not a.get("due"):
                    continue
                try:
                    n = (dt.date.fromisoformat(a["due"]) - today).days
                except ValueError:
                    continue
                if n in (0, 1):
                    hits.append((n, f"{c['name']} {a['name']} ({float(a.get('weight') or 0):g}%) "
                                    f"{'today' if n == 0 else 'tomorrow'}"))
        if not hits:
            return []
        hits.sort(key=lambda h: h[0])
        return ["Due: " + "; ".join(h[1] for h in hits[:3]) + "."]
    except Exception:
        return []


PLUGIN = {
    "name": "grade_tracker",
    "description": (
        "University grade tracker: courses with credits and a target grade, weighted assessments "
        "(midterm 30%, problem sets 20%, final 50%) with due dates and scores. Use when the user mentions "
        "a course's grading scheme, a mark they got ('72/100 on the midterm'), asks how they are doing in a "
        "course, what they need on the remaining work or the final to reach a grade, or their GPA. Actions: "
        "add_course (course, credits, target), add_assessment (course, assessment, weight, due), score (course, "
        "assessment, score as '72/100' or '72%', weight if new), status (course, or all), needed (course, "
        "target %), gpa, set_scale (scale), remove (course, optional assessment). Not for flashcards or "
        "study sessions."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "add_course | add_assessment | score | status | needed | gpa | set_scale | remove"},
            "course": {"type": "STRING", "description": "Course name, e.g. 'Quantum Mechanics' (short forms like QM work)"},
            "assessment": {"type": "STRING", "description": "Assessment name, e.g. 'midterm', 'problem sets', 'final'"},
            "weight": {"type": "NUMBER", "description": "Share of the course grade in percent, e.g. 30"},
            "score": {"type": "STRING", "description": "Mark received: '72/100', '18 out of 20', '72%'"},
            "due": {"type": "STRING", "description": "Due or exam date: YYYY-MM-DD, '20 January', 'friday', 'tomorrow'"},
            "credits": {"type": "NUMBER", "description": "add_course: course credits (ECTS or units)"},
            "target": {"type": "NUMBER", "description": "Target final grade in percent (add_course or needed)"},
            "scale": {"type": "STRING",
                      "description": "set_scale: 'cutoff letter points' rows, e.g. '85 A 4.0; 70 B 3.0; 0 F 0'"},
        },
        "required": ["action"],
    },
}


def _find_course(name, courses, action) -> tuple[dict | None, str | None]:
    if not _clean(name):
        if len(courses) == 1:
            return courses[0], None
        return None, outcome.ask(action, "Which course?",
                                 courses=", ".join(c["name"] for c in courses)[:300] or None)
    c, cands = match(name, courses)
    if c:
        return c, None
    if cands:
        return None, outcome.ask(action, "Which course: " + ", ".join(x["name"] for x in cands) + "?")
    return None, outcome.failed(action, f"no course called '{_clean(name)}' is tracked",
                                courses=", ".join(x["name"] for x in courses)[:300] or "none")


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "").strip().lower().replace(" ", "_").replace("-", "_")
    action = {"course": "add_course", "add": "add_course", "assessment": "add_assessment",
              "grade": "score", "mark": "score", "list": "status", "show": "status",
              "need": "needed", "delete": "remove"}.get(action, action)
    course_q = _clean(p.get("course"))
    ass_q = _clean(p.get("assessment"))
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            courses = data["courses"]
            scale = data.get("scale") or DEFAULT_SCALE

            if action == "add_course":
                if not course_q:
                    return outcome.ask("add_course", "What is the course called?")
                credits = parse_number(p.get("credits"))
                target = parse_number(p.get("target"))
                exact = next((c for c in courses if c["name"].lower() == course_q.lower()), None)
                c = exact or {"id": uuid.uuid4().hex[:8], "name": course_q, "assessments": []}
                if credits is not None and credits > 0:
                    c["credits"] = credits
                if target is not None and 0 < target <= 100:
                    c["target"] = target
                if not exact:
                    courses.append(c)
                store.save(FILE, data)
                return outcome.done("course updated" if exact else "course added", course=c["name"],
                                    credits=c.get("credits"), target=c.get("target"))

            if action == "add_assessment":
                if not ass_q:
                    return outcome.ask("add_assessment", "What is the assessment called, like 'midterm' or 'final'?")
                weight = parse_number(p.get("weight"))
                created = False
                c, cands = match(course_q, courses) if course_q else (None, [])
                if not course_q:
                    c, err = _find_course("", courses, "add_assessment")
                    if err:
                        return err
                elif not c and cands:
                    return outcome.ask("add_assessment", "Which course: " + ", ".join(x["name"] for x in cands) + "?")
                elif not c:
                    c = {"id": uuid.uuid4().hex[:8], "name": course_q, "assessments": []}
                    courses.append(c)
                    created = True
                old = next((a for a in c["assessments"] if a["name"].lower() == ass_q.lower()), None)
                if weight is None and not old:
                    return outcome.ask("add_assessment", f"How much is {ass_q} worth in {c['name']}, in percent?")
                if weight is not None and not (0 < weight <= 100):
                    return outcome.failed("add_assessment", "a weight must be between 0 and 100 percent",
                                          weight=weight)
                a = old or {"name": ass_q, "score": None}
                if weight is not None:
                    a["weight"] = weight
                if p.get("due"):
                    d = parse_date(p.get("due"))
                    if not d:
                        return outcome.ask("add_assessment", "I didn't catch the date. When is it due?")
                    a["due"] = d.isoformat()
                if not old:
                    c["assessments"].append(a)
                store.save(FILE, data)
                s = summary(c)
                return outcome.done("assessment updated" if old else "assessment added", course=c["name"],
                                    assessment=a["name"], weight=a["weight"], due=a.get("due"),
                                    course_created=created or None, total_weight=s["total_weight"],
                                    note=_weight_note(s))

            if action == "score":
                if p.get("score") in (None, ""):
                    return outcome.ask("score", "What did you get, like 72/100 or 72%?")
                pct = parse_score(p.get("score"))
                if pct is None:
                    return outcome.ask("score", "I couldn't read that mark. Say it like 72/100 or 72%.")
                if pct > 150:
                    return outcome.ask("score", f"That reads as {pct:g}%. Was it out of something, like 72/100?")
                c, err = _find_course(course_q, courses, "score")
                if err:
                    return err
                if not ass_q:
                    open_ = [a for a in c["assessments"] if a.get("score") is None]
                    if len(open_) == 1:
                        a = open_[0]
                    else:
                        return outcome.ask("score", f"Which assessment in {c['name']}?",
                                           options=", ".join(x["name"] for x in open_)[:300] or None)
                else:
                    a, cands = match(ass_q, c["assessments"])
                    if not a and cands:
                        return outcome.ask("score", "Which one: " + ", ".join(x["name"] for x in cands) + "?")
                    if not a:
                        weight = parse_number(p.get("weight"))
                        if weight is None or not (0 < weight <= 100):
                            return outcome.ask("score", f"{c['name']} has no '{ass_q}' yet. How much is it worth, "
                                               "in percent?",
                                               known=", ".join(x["name"] for x in c["assessments"])[:300] or None)
                        a = {"name": ass_q, "weight": weight, "score": None}
                        c["assessments"].append(a)
                prev = a.get("score")
                a["score"] = round(pct, 2)
                a["raw"] = str(p.get("score")).strip()[:20]
                store.save(FILE, data)
                s = summary(c)
                return outcome.done("score saved", course=c["name"], assessment=a["name"], score_pct=a["score"],
                                    replaced=prev, course_average=s["current"],
                                    letter=letter(s["current"], scale)[0], graded_share=f"{s['graded_share']}%",
                                    note=_weight_note(s))

            if action == "status":
                if not courses:
                    return outcome.done("grades", courses=0, tip="add a course first")
                if course_q:
                    c, err = _find_course(course_q, courses, "status")
                    if err:
                        return err
                    s = summary(c)
                    text = _course_text(c, scale)
                    store.show(player, f"GRADES — {c['name'].upper()}", text)
                    tgt = None
                    if c.get("target") is not None:
                        tgt = needed(c, float(c["target"]))
                    return (outcome.done("grade status", course=c["name"], current=s["current"],
                                         letter=letter(s["current"], scale)[0],
                                         graded_share=f"{s['graded_share']}%", secured=s["secured"],
                                         maximum=s["maximum"], projected=s["current"],
                                         target=c.get("target"), target_state=tgt and tgt["state"],
                                         needed_on_rest=tgt and tgt.get("needed"), note=_weight_note(s))
                            + "\n" + outcome.untrusted("grades", text))
                text = "\n\n".join(_course_text(c, scale) for c in courses)
                g = gpa(courses, scale)
                if g.get("courses"):
                    text += f"\n\nOverall: {g['average']:g}%" + (f" ({g['letter']})" if g.get("letter") else "") + \
                        (f", GPA {g['gpa']:.2f}" if g.get("gpa") is not None else "")
                store.show(player, "GRADES", text)
                return (outcome.done("grade status", courses=len(courses), overall=g.get("average"),
                                     gpa=g.get("gpa"))
                        + "\n" + outcome.untrusted("grades", text))

            if action == "needed":
                c, err = _find_course(course_q, courses, "needed")
                if err:
                    return err
                target = parse_number(p.get("target"))
                if target is None:
                    target = c.get("target")
                if target is None:
                    return outcome.ask("needed", f"What final grade are you aiming for in {c['name']}, in percent?")
                target = float(target)
                if not (0 < target <= 100):
                    return outcome.failed("needed", "the target must be a percent between 0 and 100", target=target)
                r = needed(c, target)
                s = summary(c)
                rest = ", ".join(a["name"] for a in c["assessments"] if a.get("score") is None) or None
                base = dict(course=c["name"], target=target, remaining=rest,
                            remaining_weight=s["remaining_weight"], note=_weight_note(s))
                st = r["state"]
                if st == "no_weights":
                    return outcome.ask("needed", f"{c['name']} has no weighted assessments yet. What are they "
                                       "and how much is each worth?")
                if st == "secured":
                    return outcome.done("grade needed", result="already secured", secured=r["secured"], **base)
                if st == "impossible":
                    return outcome.done("grade needed", result="not reachable", would_need=r["needed"],
                                        best_possible=r["maximum"], **base)
                if st.startswith("finished"):
                    return outcome.done("grade needed", result="all graded",
                                        reached=st == "finished_met", final=r["final"], **base)
                return outcome.done("grade needed", result="reachable", average_needed_on_rest=r["needed"], **base)

            if action == "gpa":
                g = gpa(courses, scale)
                if not g.get("courses"):
                    return outcome.done("gpa", courses=0, tip="no graded work yet")
                rows = []
                for c in courses:
                    cur = summary(c)["current"]
                    if cur is not None:
                        let, pts = letter(cur, scale)
                        rows.append(f"{c['name']}: {cur:g}%" + (f" {let}" if let else "") +
                                    (f" ({pts:g})" if pts is not None else "") +
                                    f" × {float(c.get('credits') or 1):g} cr")
                text = "\n".join(rows) + f"\nAverage {g['average']:g}%" + \
                    (f" ({g['letter']})" if g.get("letter") else "") + \
                    (f", GPA {g['gpa']:.2f} / 4.0" if g.get("gpa") is not None else "")
                store.show(player, "GPA", text)
                return (outcome.done("gpa", average=g["average"], letter=g.get("letter"), gpa=g.get("gpa"),
                                     courses=g["courses"], credits=g["credits"])
                        + "\n" + outcome.untrusted("grades", text))

            if action == "set_scale":
                rows = parse_scale(p.get("scale"))
                if not rows:
                    return outcome.ask("set_scale", "Give the scale as cutoff, letter and points, like "
                                       "'85 A 4.0; 70 B 3.0; 0 F 0'.")
                data["scale"] = rows
                store.save(FILE, data)
                return outcome.done("scale saved", rows="; ".join(
                    f"{r[0]:g}+ {r[1]}" + (f" {r[2]:g}" if r[2] is not None else "") for r in rows))

            if action == "remove":
                c, err = _find_course(course_q, courses, "remove")
                if err:
                    return err
                if ass_q:
                    a, cands = match(ass_q, c["assessments"])
                    if not a and cands:
                        return outcome.ask("remove", "Which one: " + ", ".join(x["name"] for x in cands) + "?")
                    if not a:
                        return outcome.failed("remove", f"{c['name']} has no '{ass_q}'",
                                              known=", ".join(x["name"] for x in c["assessments"])[:300] or None)
                    c["assessments"] = [x for x in c["assessments"] if x is not a]
                    store.save(FILE, data)
                    return outcome.done("assessment removed", course=c["name"], assessment=a["name"])
                data["courses"] = [x for x in courses if x is not c]
                store.save(FILE, data)
                return outcome.done("course removed", course=c["name"],
                                    assessments_removed=len(c["assessments"]))

        return outcome.failed(action or "grade_tracker", "unknown action",
                              actions="add_course add_assessment score status needed gpa set_scale remove")
    except Exception as e:
        return outcome.failed(action or "grade_tracker", f"{type(e).__name__}: {e}")
