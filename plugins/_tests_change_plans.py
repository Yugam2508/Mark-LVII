"""Offline tests for changing a whole stretch of the day at once.

    python -m plugins._tests_change_plans

Uses the small fake Google of _tests_mail_actions.
"""
from __future__ import annotations

import base64
import datetime as dt
import email
import sys
import traceback

from plugins import _tests_mail_actions as t                               # sets up the fakes
from actions import reminder                                               # noqa: E402
from core import addons, confirm, undo                                     # noqa: E402
from core.routines import desktop                                          # noqa: E402
from plugins import _change_plans as cp, calendar_control as cal, gmail_control as gm, _writing   # noqa: E402

NOW, iso = t.NOW, t.iso                                                    # Tuesday 22 December, 10:00
_writing._user_name = lambda: "Yugam"
RIYA = {"displayName": "Riya Shah", "email": "riya@lab.com"}
ME = {"email": "me@x.com", "self": True}
PANELS: list = []


def ev(i, title, h, mins=60, day=22, **more):
    s = dt.datetime(2026, 12, day, h).astimezone()
    return {"id": i, "summary": title, "start": {"dateTime": s.isoformat()},
            "end": {"dateTime": (s + dt.timedelta(minutes=mins)).isoformat()}, **more}


def fresh(*events):
    t.fresh()
    PANELS.clear()
    cp_reminders(lambda *a: [])
    addons.edit = lambda title, fields, actions, **k: PANELS.append((title, fields, actions)) or True
    t.G.events_.update({e["id"]: e for e in events})
    # A send needs a drafts box that can be updated and sent.
    t.Drafts.update = lambda s, userId, id, body: t.Exe(lambda: s.g.drafts_.append(body["message"] and body) or {"id": id})
    t.Drafts.send = lambda s, userId, body: t.Exe(lambda: s.g.sent.append(body) or {"id": "S"})


def cp_reminders(fn):
    reminder.coming = fn


REAL_COMING = reminder.coming


def change(**p):
    r = cal.run({"action": "change", **p})
    return r, (t.SHOWN[-1][1] if t.SHOWN else "")


def yes(values=None):
    p = confirm._pending
    return p.run_edited(values) if values is not None else p.run()


def start(i): return t.G.events_[i]["start"]["dateTime"]


def when(i): return dt.datetime.fromisoformat(start(i))


def at(h, m=0, day=22): return dt.datetime(2026, 12, day, h, m).astimezone()


def words(draft):
    m = email.message_from_bytes(base64.urlsafe_b64decode(draft["message"]["raw"]))
    return f"To: {m['To']}\n" + m.get_payload(decode=True).decode()


def test_push_everything_after_three():
    fresh(ev("a", "Read paper", 14), ev("b", "Gym", 15), ev("c", "Write", 16, 90), ev("d", "Dentist", 17),
          ev("e", "Project review", 18, attendees=[ME, RIYA]), ev("f", "Flight SQ322 to London", 21))
    before = {i: start(i) for i in t.G.events_}
    r, card = change(range="today", from_time="15:00", by_minutes=60)
    assert {i: start(i) for i in t.G.events_} == before and not t.G.drafts_, "nothing before the yes"
    assert "Read paper" not in card and "Gym: Tue 15:00 to 16:00" in card and "overlaps 17:00 Dentist" in card, card
    assert "ask Riya Shah about 19:00" in card and "Dentist, Tue 17:00: it looks like its time is fixed" in card and "Flight" in card, card
    assert "<<<UNTRUSTED source=calendar>>>" in r
    res = yes()
    assert res.startswith("status=done") and "moved=2" in res and "drafts=1" in res, res
    assert when("b") == at(16) and when("c") == at(17) and [start(i) for i in "adef"] == [before[i] for i in "adef"]
    assert t.G.events_["c"]["end"]["dateTime"] == at(18, 30).isoformat(), "the length stays"
    raw = words(t.G.drafts_[0])
    assert "To: riya@lab.com" in raw and "Could we move it to 19:00 instead?" in raw and not t.G.sent, raw
    undo.undo_last()
    assert {i: when(i) for i in t.G.events_} == {i: dt.datetime.fromisoformat(before[i]) for i in before}


def test_sick_today():
    fresh(ev("a", "Read paper", 14), ev("w", "Standup notes", 11, recurringEventId="r"), ev("b", "Tidy desk", 15),
          ev("m", "Supervisor meeting", 16, attendees=[ME, RIYA]), ev("x", "Busy", 14, 60, day=23), ev("n", "Now on", 9, 120))
    r, card = change(range="today")
    assert "Read paper: Tue 14:00 to Wed 23 Dec 13:00" in card or "Read paper: Tue 14:00 to Wed 23 Dec 15:00" in card, card
    assert "it repeats" in card and "Now on" not in card and "ask Riya Shah for another time" in card, card
    yes()
    a, b = when("a"), when("b")
    assert a.day == b.day == 23 and abs(a - b) >= dt.timedelta(hours=1) and when("x") == at(14, day=23), (a, b)
    raw = words(t.G.drafts_[0])
    assert "sick" not in raw.lower() and "ill" not in raw.lower().replace("will", "") and "another time" in raw, raw


def test_note_is_sent_only_by_the_button():
    fresh(ev("m", "Review", 16, attendees=[ME, RIYA]), ev("n", "Budget", 17, attendees=[ME, {"email": "al@x.com"}]))
    change(range="today")
    yes()
    (title, fields, (send, *_)), = PANELS
    assert "NOT SENT" in title and send["label"] == "SEND ALL 2" and not t.G.sent
    v = {f["key"]: f["value"] for f in fields}
    ok, msg = send["run"]({**v, "2_body": ""})
    assert ok and len(t.G.sent) == 1, msg
    send["run"](v)
    assert len(t.G.sent) == 2, "the first is not sent twice"


def test_no_means_nothing_and_edit_is_followed():
    fresh(ev("a", "Read paper", 14), ev("d", "Dentist", 17), ev("m", "Review", 16, attendees=[ME, RIYA]))
    change(range="today", by_minutes=30)
    confirm.resolve(False)
    assert when("a") == at(14) and not t.G.drafts_
    change(range="today", by_minutes=30)
    keys = {f["label"].split(",")[0].split(":")[0]: f["key"] for f in confirm.pending_fields()}
    res = yes({keys["Read paper"]: "", keys["Dentist"]: "2026-12-23 09:00", keys["Review"]: ""})
    assert when("a") == at(14) and when("d") == at(9, day=23) and not t.G.drafts_, res
    fresh(ev("a", "Read paper", 14))
    change(range="today", by_minutes=30)
    res = yes({"1": "whenever"})
    assert "couldn't read the time" in res and when("a") == at(14), res


def test_changed_while_the_card_was_up():
    fresh(ev("a", "Read paper", 14), ev("b", "Gym", 15))
    change(range="today", by_minutes=60)
    t.G.events_["a"]["attendees"] = [RIYA]
    t.G.events_["b"].update(ev("b", "Gym", 20))
    res = yes()
    assert res.startswith("status=failed") and when("a") == at(14) and when("b") == at(20), res


def test_undo_leaves_what_was_moved_again():
    fresh(ev("a", "Read paper", 14), ev("b", "Gym", 15))
    change(range="today", by_minutes=60)
    yes()
    t.G.events_["a"].update(ev("a", "Read paper", 20))
    said = undo.undo_last()
    assert when("a") == at(20) and when("b") == at(15) and "1 of 2" in str(said), said


def test_other_day_and_odd_requests():
    fresh(ev("a", "Read paper", 14))
    _, card = change(range="today", to_day="thursday")
    yes()
    assert when("a") == at(14, day=24), card
    for bad in ({"by_minutes": 9999}, {"from_time": "teatime"}, {"to_day": "2020-01-01"}, {"from_time": "18:00", "until_time": "17:00"},
                {"range": "this_week", "to_day": "friday"}):
        r, _ = change(**{"range": "today", **bad})
        assert r.startswith("status=ask"), (bad, r)
    fresh(ev("f", "EE3331C Lecture", 14))
    r, card = change(range="today", by_minutes=30)
    assert "moved=0" in r and confirm._pending is None
    # Earlier, into the past: stays.
    fresh(ev("a", "Read paper", 11))
    r, _ = change(range="today", by_minutes=-120)
    assert "moved=0" in r and "already be past" in r, r
    # Late at night is said.
    fresh(ev("a", "Read paper", 20))
    assert "outside your day" in change(range="today", by_minutes=180)[1]


def test_who_gets_the_note():
    hidden = ev("m", "Party", 16, attendees=[ME, RIYA, {"email": "al@x.com"}], guestsCanSeeOtherGuests=False)
    boss = ev("n", "All hands", 17, attendees=[ME, RIYA] + [{"email": f"p{i}@x.com"} for i in range(40)],
              organizer={"email": "boss@x.com", "displayName": "Bo Ss"})
    crowd = ev("o", "My talk", 18, attendees=[ME] + [{"email": f"p{i}@x.com"} for i in range(40)], organizer={"self": True, "email": "me@x.com"})
    fresh(hidden, boss, crowd)
    _, card = change(range="today")
    assert "can't see each other" in card and "All hands, Tue 17:00: ask Bo Ss" in card and "too many people" in card, card


def test_reminders_move_and_come_back():
    class Engine:
        def __init__(s): s.rows, s.n = [], 0
        def list(s): return [dict(r) for r in s.rows]
        def add(s, name, kind, text, trigger, source):
            s.n += 1
            s.rows.append({"id": f"r{s.n}", "text": text, "source": source, "enabled": True, "next_ts": trigger["rule"]["at_ts"]})
            return s.rows[-1]
        def remove(s, i): s.rows = [r for r in s.rows if r["id"] != i]
    eng, gone = Engine(), []
    keep = (reminder._get_os, reminder._schedule_linux, reminder._unschedule, reminder._scripts_dir, reminder._mirror_to_cloud, desktop.engine)
    folder = t._tmp / "scripts"
    folder.mkdir(exist_ok=True)
    fake = reminder.reminder
    try:
        reminder.reminder, reminder._get_os = t._real_reminder, lambda: "linux"
        reminder._schedule_linux = lambda when, name, path: name
        reminder._unschedule = lambda o, job, path: gone.append(job) or path.unlink()
        reminder._scripts_dir, reminder._mirror_to_cloud, desktop.engine = lambda: folder, lambda *a: "", lambda: eng
        for text in ("Call \"Mum\"", "Stretch"):
            reminder.reminder({"date": "2099-01-01", "time": "16:00", "message": text}, undo_out=[])
        day = lambda h: dt.datetime(2099, 1, 1, h).astimezone()
        recs = REAL_COMING(day(15), day(23))
        assert [r["text"] for r in recs] == ['Call "Mum"', "Stretch"] and not REAL_COMING(day(17), day(23))
        back = reminder.move(recs[0], day(17))
        assert [(r["text"], r["at"]) for r in REAL_COMING(day(15), day(23))] == [("Stretch", day(16)), ('Call "Mum"', day(17))]
        assert len(gone) == 1 and len(list(folder.glob("*.py"))) == 2, "only its own notification went"
        back()
        assert sorted((r["text"], r["at"]) for r in REAL_COMING(day(15), day(23))) == [('Call "Mum"', day(16)), ("Stretch", day(16))]
        assert len(list(folder.glob("*.py"))) == 2
    finally:
        (reminder._get_os, reminder._schedule_linux, reminder._unschedule, reminder._scripts_dir, reminder._mirror_to_cloud, desktop.engine) = keep
        reminder.reminder = fake


def test_reminders_are_on_the_card():
    fresh(ev("a", "Read paper", 14))
    cp_reminders(lambda s, e: [{"id": "r", "text": "Call Mum", "at": at(16)}])
    moved = []
    keep, reminder.move = reminder.move, lambda rec, new: moved.append(new) or (lambda: moved.append("back"))
    try:
        _, card = change(range="today", from_time="15:00", by_minutes=60)
        assert "Call Mum: Tue 16:00 to 17:00" in card and "Read paper" not in card, card
        yes()
        undo.undo_last()
        assert moved == [at(17), "back"]
    finally:
        reminder.move = keep


if __name__ == "__main__":
    passed = failed = 0
    for _name, _fn in list(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            try:
                _fn()
                passed += 1
                print("  PASS ", _name)
            except Exception:
                failed += 1
                print("  FAIL ", _name)
                traceback.print_exc()
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
