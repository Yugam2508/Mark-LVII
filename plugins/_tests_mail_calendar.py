"""Offline tests for inbox triage, reply drafts, archive and calendar free/move.
A fake Google service stands in for Gmail and Calendar; no network, no model.

    python -m pytest -q plugins/_tests_mail_calendar.py
"""
import base64, datetime as dt, sys, types, json
import pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from plugins import _inbox, gmail_control as gm, calendar_control as cal, daily_briefing as db
from plugins import _google_auth as gauth
from core import gemini

class Exe:
    def __init__(s, v): s.v = v
    def execute(s): return s.v

def b64(t): return base64.urlsafe_b64encode(t.encode()).decode()

MSGS = {
 "a": {"id":"a","threadId":"ta","labelIds":["INBOX","UNREAD","IMPORTANT"],"snippet":"Can you send the report by Friday?",
       "payload":{"headers":[{"name":"From","value":"Sarah Lee <sarah@work.com>"},{"name":"Subject","value":"Report"},{"name":"Message-ID","value":"<m1@x>"}],
                  "mimeType":"text/plain","body":{"data":b64("Hi, can you send the report by Friday?\n\nOn Mon, Bob wrote:\n> old stuff")}}},
 "b": {"id":"b","threadId":"tb","labelIds":["INBOX","UNREAD","CATEGORY_PROMOTIONS"],"snippet":"50% off",
       "payload":{"headers":[{"name":"From","value":"Shop <deals@shop.com>"},{"name":"Subject","value":"Sale"}]}},
 "c": {"id":"c","threadId":"tc","labelIds":["INBOX","UNREAD"],"snippet":"Your order shipped",
       "payload":{"headers":[{"name":"From","value":"no-reply@amazon.com"},{"name":"Subject","value":"Shipped"}]}},
 "d": {"id":"d","threadId":"td","labelIds":["INBOX","UNREAD"],"snippet":"weekly digest",
       "payload":{"headers":[{"name":"From","value":"News <news@site.com>"},{"name":"Subject","value":"Digest"},{"name":"List-Unsubscribe","value":"<mailto:x>"}]}},
 "e": {"id":"e","threadId":"te","labelIds":["INBOX","UNREAD"],"snippet":"hi",
       "payload":{"headers":[{"name":"From","value":"Mum <mum@gmail.com>"},{"name":"Subject","value":"Dinner"}]}},
}
calls = []
class Msgs:
    def list(s, **k): return Exe({"messages":[{"id":i} for i in MSGS]})
    def get(s, userId, id, **k): return Exe(MSGS[id])
    def batchModify(s, userId, body): calls.append(("batch", body)); return Exe({})
class Drafts:
    def create(s, userId, body): calls.append(("draft_create", body)); return Exe({"id":"D1"})
    def update(s, userId, id, body): calls.append(("draft_update", id)); return Exe({"id":id})
    def send(s, userId, body): calls.append(("draft_send", body)); return Exe({"id":"S1"})
class Threads:
    def get(s, userId, id, **k): return Exe({"messages":[MSGS["a"]]})
class Users:
    def messages(s): return Msgs()
    def drafts(s): return Drafts()
    def threads(s): return Threads()
class Gmail:
    def users(s): return Users()

today = dt.date.today()
def T(h, m, d=today): return dt.datetime.combine(d, dt.time(h, m)).astimezone().isoformat()
EVENTS = [
 {"id":"e1","summary":"Lecture","start":{"dateTime":T(9,0)},"end":{"dateTime":T(11,0)}},
 {"id":"e2","summary":"Lunch","start":{"dateTime":T(12,0)},"end":{"dateTime":T(13,0)}},
 {"id":"e3","summary":"Holiday","start":{"date":today.isoformat()},"end":{"date":(today+dt.timedelta(days=1)).isoformat()}},
]
class Events:
    def list(s, **k):
        lo = k.get("timeMin"); hi = k.get("timeMax")
        out=[]
        for e in EVENTS:
            if "dateTime" in e["start"] and lo and hi:
                if not (e["start"]["dateTime"] < hi and e["end"]["dateTime"] > lo): continue
            out.append(e)
        return Exe({"items": out})
    def insert(s, calendarId, body): calls.append(("insert", body)); return Exe({"id":"new", **body})
    def get(s, calendarId, eventId): return Exe([e for e in EVENTS if e["id"]==eventId][0])
    def patch(s, calendarId, eventId, body):
        calls.append(("patch", body)); e=dict([e for e in EVENTS if e["id"]==eventId][0]); e.update({k:{kk:vv for kk,vv in v.items() if vv is not None} for k,v in body.items()}); return Exe(e)
class Cal:
    def events(s): return Events()

gauth.service = lambda api, v: Gmail() if api == "gmail" else Cal() if api=="calendar" else None
gauth.libraries_installed = lambda: True

def test_rules_and_fallback():
    gemini.as_json = lambda *a, **k: None   # model down
    items = _inbox.triage(Gmail())
    g = {it["id"]: it["group"] for it in items}
    assert g == {"a":"important","b":"bulk","c":"fyi","d":"bulk","e":"fyi"}, g
    assert [it["group"] for it in items] == ["important","fyi","fyi","bulk","bulk"]

def test_model_and_vip_and_injection_safe():
    seen = {}
    def fake(prompt, **k):
        seen["p"] = prompt
        return [{"n":1,"group":"reply","gist":"Wants the report by Friday"},{"n":2,"group":"fyi","gist":"dinner"},{"n":9,"group":"reply"},{"n":"x"}]
    gemini.as_json = fake
    items = _inbox.classify(_inbox.fetch(Gmail()), vips=["mum@gmail.com"])
    g = {it["id"]: it["group"] for it in items}
    assert g["a"]=="reply" and g["e"]=="important" and g["b"]=="bulk", g
    assert "DATA" in seen["p"] and "Sale" not in seen["p"]   # bulk never sent to the model
    txt = _inbox.render(items)
    assert txt.startswith("NEEDS YOUR REPLY (1)") and "1. Sarah Lee" in txt, txt

def test_triage_action_then_archive_group_and_undo():
    gemini.as_json = lambda *a, **k: None
    calls.clear()
    r = gm.run({"action":"triage"})
    assert r.startswith("status=done") and "newsletters=2" in r, r
    r = gm.run({"action":"archive","group":"bulk"})
    assert "count=2" in r, r
    assert calls[-1][1]["ids"] == ["b","d"] and calls[-1][1]["removeLabelIds"] == ["INBOX"]
    r = gm.run({"action":"unarchive"})
    assert calls[-1][1]["addLabelIds"] == ["INBOX"], calls[-1]
    assert gm.run({"action":"unarchive"}).startswith("status=failed")

def test_summarize_strips_quotes():
    gm.run({"action":"triage"})
    got = {}
    gemini.text = lambda prompt, **k: got.setdefault("p", prompt) and "Sarah wants the report by Friday."
    r = gm.run({"action":"summarize","message_number":1})
    assert "report by Friday" in r and "old stuff" not in got["p"], (r, got)
    gemini.text = lambda *a, **k: ""
    r = gm.run({"action":"summarize","message_number":1})
    assert "model unavailable" in r

def test_draft_reply_never_sends():
    import threading, time
    from plugins import _writing
    from core import addons
    said = []
    addons.say = lambda s: said.append(s) or True
    _writing.write = lambda prompt, **k: ("Sure, I'll send it Thursday.", "gemini")
    gm.run({"action":"triage"})
    calls.clear()
    r = gm.run({"action":"draft_reply","message_number":1,"body":"yes thursday"})
    assert r.startswith("status=started"), r
    for _ in range(50):
        if said: break
        time.sleep(0.05)
    assert said and "not sent" in said[0], said
    kinds = [c[0] for c in calls]
    assert kinds == ["draft_create"], kinds
    raw = base64.urlsafe_b64decode(calls[0][1]["message"]["raw"]).decode()
    assert "In-Reply-To: <m1@x>" in raw and "Re: Report" in raw and calls[0][1]["message"]["threadId"]=="ta"

def test_free_slots_pure():
    d = dt.date(2026,12,10)
    t = lambda h,m=0: dt.datetime(2026,12,10,h,m)
    s = cal.free_slots([(t(9),t(11)),(t(10),t(10,30)),(t(12),t(13))], t(8), t(18), 30)
    assert s == [(t(8),t(9)),(t(11),t(12)),(t(13),t(18))], s
    assert cal.free_slots([(t(7),t(19))], t(8), t(18)) == []
    assert cal.free_slots([(t(8,10),t(18))], t(8), t(18), 30) == []

def test_free_action_tomorrow_and_today():
    r = cal.run({"action":"free","range":"tomorrow","duration_minutes":60})
    assert "08:00–22:00" in r and "slots=1" in r, r
    global EVENTS
    tm = today + dt.timedelta(days=1)
    EVENTS.append({"id":"e4","summary":"Gym","start":{"dateTime":T(18,0,tm)},"end":{"dateTime":T(19,0,tm)}})
    r = cal.run({"action":"free","range":"tomorrow"})
    assert "08:00–18:00" in r and "19:00–22:00" in r, r

def test_create_reminder_and_clash():
    calls.clear()
    start = f"{today.isoformat()} 10:30"
    r = cal.run({"action":"create","title":"Call","start":start,"reminder_minutes":30})
    body = [c for c in calls if c[0]=="insert"][0][1]
    assert body["reminders"]["overrides"][0]["minutes"] == 30
    assert "clashes=1" in r and "Lecture" in r and "Holiday" not in r, r

def test_move_keeps_length():
    cal.run({"action":"list","range":"today"})
    calls.clear()
    tm = (today + dt.timedelta(days=2)).isoformat()
    r = cal.run({"action":"move","event_number":1,"start":f"{tm} 14:00"})
    p = calls[0][1]
    s = dt.datetime.fromisoformat(p["start"]["dateTime"]); e = dt.datetime.fromisoformat(p["end"]["dateTime"])
    assert e - s == dt.timedelta(hours=1) or e - s == dt.timedelta(hours=2), (s, e)
    assert "was=" in r and "now=" in r and "move it back" in r, r

def test_weekday_parse():
    w, allday = cal._parse_start("friday 15:00")
    assert w.weekday() == 4 and w.hour == 15 and w.date() > today and not allday
    assert cal._parse_start("next monday")[0].weekday() == 0
    assert cal._parse_start("blah 10:00") is None
    assert cal._parse_start("2026-12-25")[1] is True

def test_briefing_email_and_free():
    gemini.as_json = lambda *a, **k: [{"n":1,"group":"reply","gist":"report by Friday"}]
    lines = db.inbox_lines()
    assert lines[0].startswith("Needs your reply (1): Sarah Lee: report by Friday"), lines
    assert gm._last[0]["id"] == "a"
    day = db.compose()
    assert "Email:" in day["data"], day["data"]


if __name__ == "__main__":
    # Also runs without pytest (python -m plugins._tests_mail_calendar, run_tests.py).
    import traceback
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
