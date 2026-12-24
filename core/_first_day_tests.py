"""
Self-test for core/first_day.py and plugins/first_day.py: the guided setup, with a fake window, phone and clock.

    python -m core._first_day_tests

Not covered (needs the real thing): whether the steps read well out loud, and the steps themselves.
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import addons, check_yourself as cy, first_day as fd
from plugins import first_day as plugin, phone_control, self_check

_ok = _fail = 0


def check(name, cond, detail=""):
    global _ok, _fail
    _ok, _fail = _ok + bool(cond), _fail + (not cond)
    if not cond:
        print(f"  FAIL {name} {detail}")


tmp = Path(tempfile.mkdtemp())
fd.PATH, cy.PATH = tmp / "first_day.json", tmp / "check.json"
have = {s.key: False for s in fd.STEPS if s.have}
for step in fd.STEPS:
    if step.have and step.key != "check":
        step.have = lambda k=step.key: have[k]
phone_up = [False]
mic = [True]
fd.NEEDS["phone"] = (lambda: phone_up[0], "no phone was linked")
fd.NEEDS["mic"] = (lambda: mic[0], "this PC has no microphone")
on_phone: list = []
phone_control.phone_info = lambda: {"name": "Someones Phone", "abilities": ["pick_up", "self_check"]} if phone_up[0] else None
phone_control.phone = lambda a, args=None, timeout=0: on_phone.append((a, args)) or {"ok": True}


class Hud:
    panels: list = []
    opened: list = []
    notices: list = []

    def show_editable(self, title, fields, actions, note="", copy=""):
        self.panels.append((title, fields, actions, note, copy))

    def open_setup(self, part): self.opened.append(part)
    def show_notice(self, title, text, kind="info"): self.notices.append(text)
    def show_content(self, title, text): pass
    def write_log(self, text): pass


hud = Hud()
told: list = []
addons.bind(player=hud, say=lambda t: None)
addons.notify = lambda title, text, instruction, **k: told.append(instruction)


def wait(cond, s=5.0):
    until = time.monotonic() + s
    while time.monotonic() < until:
        if cond():
            return True
        time.sleep(0.02)
    return False


def press(label, **values):
    """Press a button on the panel that shows, and wait for the next panel."""
    n = len(hud.panels)
    action = next(a for a in hud.panels[-1][2] if a["label"] == label)
    out = action["run"](values)
    wait(lambda: len(hud.panels) > n)
    return out


def shown():
    return fd._load().get("shown")


def answer(said, **more):
    return plugin.run({"action": "answer", "answer": said, **more}, hud)


def close_and_open():
    fd.BOOT = f"{float(fd.BOOT) + 1:.3f}"


# ── before anything was started ──────────────────────────────────────────────
check("nothing yet", not fd.started() and not fd.active() and fd.current() is None)
check("an answer to nothing", "status=failed" in answer("yes"))
fd.heard("open_app", "status=failed action=open_app reason=x")
check("a failed tool starts no file", not fd.PATH.exists())
check("offered once", "walk you through" in fd.offer() and fd.offer() == "" and not fd.started())

# ── the setup: what is there is not asked ────────────────────────────────────
have.update(key=True, sync=True)
out = plugin.run({}, hud)
check("skips what is there", shown() == "audio" and "key" not in fd._load()["plan"], out)
check("counts only the rest", "1 of " in hud.panels[-1][0], hud.panels[-1][0])
press("PICK THEM")
check("opens the part", hud.opened == ["audio"])
have["audio"] = True
check("goes on by itself", wait(lambda: shown() == "wake") and wait(lambda: told and "Hey Jarvis" in told[-1]), told)
out = press("DONE")
check("doesn't believe it at once", shown() == "wake" and "can't see that" in hud.panels[-1][3], hud.panels[-1][3])
press("DONE")
rec = fd._load()["done"]["wake"]
check("said twice = in the report", rec["status"] == fd.FAILED and "can't see" in rec["note"], rec)
out = answer("skip")
check("no phone: phone steps are passed by", fd._load()["done"]["phone_app"]["status"] == fd.MISSING and shown() == "google", shown())
fd.start()
check("a later start asks those again", "phone_app" not in fd._load()["done"] and fd._load()["done"]["phone"]["status"] == fd.SKIPPED)
answer("skip")
check("then the check", shown() == "check", shown())

# ── check yourself, as one step ──────────────────────────────────────────────
started: list = []
real_run, self_check.run = self_check.run, lambda p, player=None: started.append(p) or "status=started action=self_check"
out = answer("yes")
check("yes starts it", started == [{"action": "start"}] and shown() == "check")
check("it knows the way back", [a["label"] for a in self_check._then(hud)] == ["ON WITH THE SETUP"])
s = cy.Session([cy.Result("Microphone", cy.WORKS, "-50 dB in a quiet moment")], {}, ["speech"])
s.at = time.time() + 1
s.save()
check("not while questions are open", fd.current().key == "check")
s.todo = []
s.save()
check("the end mentions it", "guided setup" in self_check._state(s, ""))
self_check._then(hud)[0]["run"]({})
check("on with it", shown() == "turns" and self_check._then(hud) == [], shown())
self_check.run = real_run

# ── trying things ────────────────────────────────────────────────────────────
fd.heard("weather_report", "status=done action=weather_report")
fd.heard("spotify_control", "status=failed action=spotify_control reason=\"no key at C:\\Users\\someone\"")
fd.heard("spotify_control", "status=failed action=spotify_control")
fd.heard("open_app", "Tool 'open_app' failed: boom")
press("IT DIDN'T", note="it cut me off, write to someone@example.org")
rec = fd._load()["done"]["turns"]
check("failed tools and own words kept", rec["tools"] == ["spotify_control", "open_app"] and rec["note"].startswith("it cut"), rec)
check("a tip on the next panel", "Worth trying" in hud.panels[-1][3] and shown() == "over", hud.panels[-1][3])
old = hud.panels[-1]
check("unclear", "not a clear" in answer("what's the weather"))
answer("yes, it did")
check("yes", fd._load()["done"]["over"]["status"] == fd.WORKED)
check("a stale button answers nothing", "answered already" in old[2][0]["run"]({}))
check("phone step without a phone", fd._load()["done"]["yes"]["status"] == fd.MISSING and shown() == "remember", shown())

# ── a step that needs Jarvis closed ──────────────────────────────────────────
check("only skip until then", [a["label"] for a in hud.panels[-1][2]] == ["SKIP"])
check("no answer before", "closed and opened" in answer("yes") and shown() == "remember")
hud.notices.clear()
close_and_open()
n = len(hud.panels)
plugin.at_start()
check("carries on after the restart", len(hud.panels) == n + 1 and "locker code?" in hud.panels[-1][3]
      and "Did I know it?" in hud.panels[-1][3] and not hud.notices, hud.panels[-1][3])
answer("no", note="he said 4321")
check("the end", fd.current() is None and hud.panels[-1][0] == "Setup report")

rep = fd.report()
check("report", all(x in rep for x in ("Didn't work:", "- Talking (", "he said 4321", "spotify_control, open_app",
      "Moving a talk (no phone was linked)", "JARVIS SELF-CHECK", "Asked to do: Ask")), rep)
check("report has nothing personal", not any(x in rep for x in ("someone@", "example.org", "C:\\Users")), rep)
check("report action", "report=" in plugin.run({"action": "report"}, hud) and hud.panels[-1][4] == "report")

# ── with a phone, and once more ──────────────────────────────────────────────
phone_up[0] = True
have.update(phone=True, phone_app=True, google=True, ac=True, wake=True)
check("failed ones again", fd.retry_failed() == 3 and fd.current().key == "turns", shown())
cy.PATH.unlink()
plugin.run({"action": "restart"}, hud)
check("a fresh walk has no setup left", shown() == "check" and "phone" not in fd._load()["plan"], shown())
fd.settle("check", fd.SKIPPED); fd.current(); fd.settle("turns", fd.WORKED); fd.current(); fd.settle("over", fd.WORKED)
on_phone.clear()
plugin.run({"action": "status"}, hud)
check("a phone step is on the phone too", wait(lambda: on_phone) and on_phone[0][0] == "pick_up" and on_phone[0][1]["op"] == "say"
      and "I'm testing" in on_phone[0][1]["text"], on_phone)
phone_up[0] = False
out = plugin.run({"action": "status"}, hud)
check("a phone that sleeps is not a missing phone", shown() == "yes" and "open the Jarvis app" in out, out)
check("stopped halfway: told once", "stopped at step" in fd.reminder() and fd.reminder() == "")

# ── more to try, from the file ───────────────────────────────────────────────
lines = fd.more()
check("reads the list", len(lines) > 100 and len({s.key for s in lines}) == len(lines), len(lines))
check("no markdown left", not any("**" in s.do or "`" in s.do or s.do.startswith("[") for s in lines))
check("known gaps are no steps", not any("Known gaps" in s.title for s in lines))
check("titles are short", all(3 < len(s.title) < 130 for s in lines), [s.title for s in lines if not 3 < len(s.title) < 130])
check("one topic", 0 < len(fd.more("the big screen")) < 40 and all("big screen" in (s.title + s.do).lower() for s in fd.more("big screen")))
fd.MORE_FILES = (tmp / "none.md", tmp / "more.md")
fd.MORE_FILES[1].write_text("# x\n\nwords\n\n## Lectures, new\n\n- [ ] **Notes.** Say \"take\n      notes\".\n- [x] done\n- [ ] Two\n\ntext\n",
                            encoding="utf-8")
check("parsing", [(s.title, s.do) for s in fd.more()] == [("Lectures: Notes", 'Notes. Say "take notes".'), ("Lectures: Two", "Two")], fd.more())
check("nothing about that", "status=failed" in plugin.run({"action": "more", "topic": "submarines"}, hud))
while fd.current():
    fd.settle(fd.current().key, fd.SKIPPED)
out = plugin.run({"action": "more", "topic": "lectures"}, hud)
check("goes on with it", "Lectures: Notes" in out and "IT WORKED" in [a["label"] for a in hud.panels[-1][2]], out)
answer("yes")
fd.MORE_FILES[1].write_text("## Lectures\n", encoding="utf-8")
check("a line taken out by an update is passed by", fd.current() is None)

# ── a broken file ────────────────────────────────────────────────────────────
fd.PATH.write_text("{", encoding="utf-8")
check("a broken file is a new start", not fd.started() and "status=done" in plugin.run({}, hud))

print(f"first day: {_ok} ok, {_fail} failed")
sys.exit(1 if _fail else 0)
