"""
Self-test for core/check_yourself.py and plugins/self_check.py.

    python -m core._check_yourself_tests

No microphone, network, phone or key: all of them are fakes. Not covered (needs the real thing): real sound
levels, whether a person hears the test sound, a real phone's list, a real AC.
"""
from __future__ import annotations

import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import addons, check_yourself as cy, confirm, injection_guard as ig
from plugins import self_check as plugin

_ok = _fail = 0


def check(name, cond, detail=""):
    global _ok, _fail
    _ok, _fail = _ok + bool(cond), _fail + (not cond)
    if not cond:
        print(f"  FAIL {name} {detail}")


cy.PATH = Path(tempfile.mkdtemp()) / "check.json"
KEY = "AIza" + "SyFAKEfakeFAKEfake1234567890abcdefg"      # made up; in two parts, because CI looks for keys in the code
NASTY = f"403 for key={KEY} at https://example.org/x?key={KEY}, C:\\Users\\someone\\jarvis, 100.64.1.2, " \
        f"someone@example.org, /home/someone/jarvis/config, Someones Phone"
LEAKS = (KEY, "AIza", "example.org", "someone", "Someones", "100.64", "C:\\Users", "/home/")

# ── what counts as an answer ─────────────────────────────────────────────────
for said, want in (("yes", "yes"), ("Yes, I did", "yes"), ("it did", "yes"), ("ok go ahead", "yes"), ("no", "no"),
                   ("it did not", "no"), ("it didn't", "no"), ("I heard nothing", ""), ("nothing", "no"), ("skip", "skip"),
                   ("skip that one", "skip"), ("not sure", "skip"), ("yes but it didn't beep", ""), ("", ""),
                   ("what's the weather", "")):
    check(f"verdict {said!r}", cy.verdict(said) == want, cy.verdict(said))

# ── nothing personal in the report ───────────────────────────────────────────
private = {"someones phone", "someone", KEY.lower()}
check("safe strips it all", not any(x.lower() in cy.safe(NASTY, private).lower() for x in LEAKS), cy.safe(NASTY, private))
for fine in ("first word after 1.4 s", "-48 dB in a quiet moment", "missing: livekit (echo cancel), kokoro-onnx",
             "12 codes saved and the phone can send them", "Mark CXXVI · build 126074, Android 15",
             "it could not take one (PermissionError)", "the check failed (ModuleNotFoundError)"):
    check(f"safe keeps {fine!r}", cy.safe(fine, set()) == fine, cy.safe(fine, set()))


def boom():
    raise RuntimeError(NASTY)


r = cy._guard("Broken", boom)
check("an error is a result", r.status == cy.BROKEN and r.share == "the check failed (RuntimeError)")
check("its words stay here", KEY in r.detail)
slow = cy._guard("Slow", lambda: time.sleep(1), limit=0.05)
check("a hanging check ends", slow.status == cy.LOOK and "in time" in slow.share)
check("nothing to check", cy._guard("None", lambda: None) is None)

# ── Google: what is said is what is wrong ─────────────────────────────────────
from plugins import _google_auth as g  # noqa: E402

g_real = (g.TOKEN_FILE, g.check, g.service, g._wanted)
g.TOKEN_FILE = Path(tempfile.mkdtemp()) / "token.json"
check("Google not connected", cy._google()[0] == cy.SKIPPED)
g.TOKEN_FILE.write_text("{}")


def google(troubles, wanted=("gmail", "calendar"), fails=None):
    """`troubles`: api ("" = the sign-in itself) → Trouble code; `fails`: what a call to Google raises."""
    class Api:
        def __getattr__(self, _name):
            return lambda **_k: self

        def execute(self):
            if fails:
                raise fails
    g.check = lambda api="": g.Trouble(troubles[api], NASTY) if api in troubles else None
    g.service = lambda api, _v: None if api in troubles else Api()
    g._wanted = lambda _values: list(wanted)
    return cy._google()


check("Google works", google({})[:2] == (cy.WORKS, "email and calendar answer"), google({}))
check("no internet is no broken sign-in", google({"": "offline"})[0] == cy.LOOK, google({"": "offline"}))
check("signed out", google({"": "expired"})[:2] == (cy.BROKEN, "the sign-in has run out"))
left_out = google({"calendar": "permission"}, wanted=["gmail"])
check("a calendar the user left out is not broken", left_out[:2] == (cy.WORKS, "email answers"), left_out)
refused = google({"calendar": "permission"})
check("one that was asked for is", refused[:2] == (cy.BROKEN, "calendar: not allowed in the sign-in"), refused)
down = google({}, fails=ConnectionError(NASTY))
check("no answer to a call", down[0] == cy.LOOK and not any(x in down[1] for x in LEAKS), down)
g.TOKEN_FILE, g.check, g.service, g._wanted = g_real

evil_phone = {"ok": True, "data": {"version": f"Mark X {KEY}", "rows": [
    {"name": "Microphone", "status": "works"}, {"name": f"x {KEY}", "status": "broken", "share": NASTY, "detail": NASTY},
    {"name": "Bad", "status": "exploded"}, "junk", {"status": "works"}]}}
rows = cy.phone_rows(evil_phone)
check("phone rows", [x.status for x in rows] == [cy.WORKS, cy.BROKEN], rows)
check("phone rows of nonsense", cy.phone_rows({"data": 5}) == [] and cy.phone_rows({}) == [])
cy_known, cy._known_private = cy._known_private, lambda: private
s = cy.Session([r, cy.Result("Phone link", cy.WORKS, "answers in 40 ms", "Someones Phone")] + rows,
               {"phone_version": evil_phone["data"]["version"]}, [])
rep = s.report()
check("report has no leak", not any(x.lower() in rep.lower() for x in LEAKS), rep)
check("report still says it", "Broken (the check failed (RuntimeError))" in rep and "answers in 40 ms" in rep, rep)
check("own list has the detail", KEY in s.plain() and "Someones Phone" in s.plain())
cy._known_private = cy_known
import memory.config_manager as cm
real_keys = cm.load_api_keys
cm.load_api_keys = lambda: {"gemini_api_key": KEY, "plugin_config": {"x": {"ntfy_topic": "yj-secret-topic", "mode": "fast"}}}
known = cy._known_private()
check("knows the secrets", KEY.lower() in known and "yj-secret-topic" in known and "fast" not in known)
check("a word of ours is no secret", "phone" not in known and "jarvis" not in known)
cm.load_api_keys = real_keys

# ── questions, one at a time ─────────────────────────────────────────────────
sent: list = []
ctx = {"mic": True, "speakers": True, "floor": 0.001, "wake": True, "phone": True, "phone_note": True, "ac": "off"}
played: list = []
cy._BY_KEY["speakers"].before = lambda s: played.append(1)
cy._BY_KEY["speech"].yes = lambda s: cy.Result("Hearing you speak", cy.WORKS, "20 dB above the room")
import plugins.aircon as aircon
import plugins.phone_control as pc
aircon.send = lambda c: sent.append(("ac", c)) or "status=unverified action=aircon"
pc.phone = lambda a, args=None, timeout=0: sent.append((a, args)) or {"ok": True, "text": "Sent"}


def fresh(**over):
    return cy.Session([], {**ctx, **over})


s = fresh()
check("all six", s.todo == ["speakers", "speech", "stop", "wake", "phone_note", "ac"], s.todo)
check("no mic, no phone", cy.Session([], {"speakers": True, "heard_itself": True}).todo == [])
check("asks and plays", "rising sound" in s.ask() and played == [1])
s.ask()
check("asked again, not played again", played == [1])
check("not an answer", not s.answer("what's the weather") and s.question().key == "speakers")
s.answer("no")
check("no = broken", s.results[-1].status == cy.BROKEN and s.results[-1].fix)
s.ask(); s.answer("yes")
check("speech measured", s.results[-1].share == "20 dB above the room")
s.answer("skip"); s.answer("yes")
check("before the note nothing was sent", sent == [])
s.answer("no")
check("no to a permission sends nothing", sent == [] and s.results[-1].status == cy.SKIPPED)
check("ac question names the command", 'command, "off"' in s.ask(), s.ask())
s.answer("yes")
check("ac sent once", sent == [("ac", "off")] and s.question().key == "ac_seen")
back = cy.load()
check("kept on disk", back.todo == ["ac_seen"] and len(back.results) == len(s.results))
s.answer("no")
check("done", s.question() is None and s.results[-1].name == "AC by infrared" and s.results[-1].status == cy.BROKEN)
s = fresh(); s.stop()
check("stop", not s.todo and all(x.status == cy.SKIPPED for x in s.results) and "Not tried" in s.report())
cy.PATH.write_text('{"at": 1, "results": [], "ctx": {}, "todo": []}')
check("an old one is not continued", cy.load() is None)
check("ac test command", cy.ac_test_command({"power": "x"}) == "off" and cy.ac_test_command({"temp_24": "x"}) == "temp_24")

# ── the tool: a yes that acts outside must be the user's own ─────────────────
sent.clear()
shown: list = []
confirm.bind(lambda t, d: shown.append((t, d)), lambda: None)


class Hud:
    panels: list = []

    def show_editable(self, title, fields, actions, note="", copy=""):
        self.panels.append((title, fields, actions, note, copy))

    def show_content(self, title, text): pass
    def write_log(self, text): pass


hud = Hud()
addons.bind(player=hud, say=lambda t: None)
plugin._session = s = cy.Session([], ctx, ["phone_note", "ac"])
out = plugin.run({"action": "status"}, hud)
check("status asks", "May I put one test note" in out, out)
out = plugin.run({"action": "answer", "answer": "yes"}, hud)
check("a yes nobody said waits", sent == [] and "[CONFIRMATION_PENDING]" in out and shown, out)
time.sleep(0.1)          # Windows' clock moves in steps of about 16 ms
ig.user_typed("yes go ahead")
out = plugin.run({"action": "answer", "answer": "yes"}, hud)
check("their own yes sends it", sent == [("self_check", {"note": True})] and "Did the test note show up" in out, out)
out = plugin.run({"action": "answer", "answer": "yes"}, hud)
check("then the AC question", s.question().key == "ac" and "Point the phone" in out, out)
out = plugin.run({"action": "answer", "answer": "yes"}, hud)
check("an old yes doesn't count twice", len(sent) == 1 and "[CONFIRMATION_PENDING]" in out, out)
title, fields, actions, note, copy = hud.panels[-1]
check("buttons", [a["label"] for a in actions] == ["YES", "NO", "SKIP"])
actions[0]["run"]({})
check("a pressed YES is theirs", sent[-1] == ("ac", "off") and s.question().key == "ac_seen")
actions[0]["run"]({})
check("pressing again answers nothing else", s.question().key == "ac_seen" and len(sent) == 2)
time.sleep(0.6)
out = plugin.run({"action": "answer", "answer": "it beeped, yes"}, hud)
check("unclear is asked again", "not a clear" in out)
out = plugin.run({"action": "answer", "answer": "yes"}, hud)
check("finished", "finished=true" in out, out)
title, fields, actions, note, copy = hud.panels[-1]
check("list and report", [f["key"] for f in fields] == ["list", "report"] and copy == "report")
check("report action", "report=" in plugin.run({"action": "report"}, hud))

# ── the whole run on a machine with nothing ──────────────────────────────────
fake = types.ModuleType("sounddevice")
fake.query_devices = lambda *a, **k: []
sys.modules["sounddevice"] = fake
cy.QUIET[:] = [("Internet", lambda: (cy.WORKS, "20 ms")), ("Gemini key", boom), ("Notion", lambda: (cy.SKIPPED, "not set up"))]
aircon.codes = lambda: {}
s = cy.run_all()
names = {x.name: x.status for x in s.results}
check("runs without devices", names["Speakers"] == cy.BROKEN and names["Microphone"] == cy.SKIPPED
      and names["Gemini key"] == cy.BROKEN and names["AC remote"] == cy.SKIPPED and "Phone link" in names, names)
check("no questions then", s.todo == [])
check("headline", "don't work" in s.headline() or "doesn't work" in s.headline(), s.headline())
plugin._session = None
said: list = []
addons.notify = lambda title, text, instruction, **k: said.append(instruction)
check("start returns at once", "status=started" in plugin.run({}, hud))
for _ in range(100):
    if said:
        break
    time.sleep(0.05)
check("and reports later", said and "finished=true" in said[0] and KEY not in said[0], said)

print(f"check yourself: {_ok} ok, {_fail} failed")
sys.exit(1 if _fail else 0)
