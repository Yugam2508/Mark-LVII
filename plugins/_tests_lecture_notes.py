"""Offline tests for lecture and meeting notes, from "take notes" to the card with the to-dos.

    python -m plugins._tests_lecture_notes

Uses the small fake Google of _tests_mail_actions, a stand-in speech model and made-up sound.
"""
from __future__ import annotations

import datetime as dt
import sys
import time
import traceback

from plugins import _tests_mail_actions as t                               # sets up the fakes
from core import _room_recorder_tests as rt, addons, confirm, dictation, gemini, private_talk, room_recorder as rr  # noqa: E402
from plugins import _google_auth as gauth, _life_store as store, _meetings as mt, lecture_notes as ln, meeting_brief as mb, notes  # noqa: E402

wait = t.wait
mb.google_problem = lambda: None
gauth.has_access = lambda what: True
rr.can_listen_here = lambda: True

NOTES = ("SUMMARY\nLasers need gain.\n\nKEY POINTS\n- Gain must beat loss\n\nFORMULAS\n- g = N * sigma\n\n"
         "ACTION ITEMS & DEADLINES\n- Hand in problem set 3 by Friday\n\nTO LOOK UP\n- saturation")
TODO = {"agreed": [], "promises": [], "events": [],
        "tasks": [{"text": "Hand in problem set 3", "date": "2026-12-25", "quote": "Hand in problem set 3 by Friday"}]}
TOLD: list = []
BAR: list = []
SAVED: list = []
SPEECH = "The gain of the laser must be larger than the loss, which is why the mirrors matter so much. " * 3


class Screen:
    def show_recording(self, info): BAR.append(info)
    def show_content(self, *a): pass
    def show_notice(self, *a): BAR.append(a)
    def write_log(self, *a): pass


addons.notify = lambda title, text, instruction, **k: TOLD.append((instruction, k)) or "said"
addons._player = Screen()
notes.run = lambda p, **k: SAVED.append(p) or "status=done"


def fresh(*events, says=(SPEECH, "Stop taking notes."), answer=NOTES):
    for x in (TOLD, BAR, SAVED):
        x.clear()
    t.fresh(TODO)
    store.save(mt.FILE, {"items": []})
    for w, _ in rr.leftovers():
        rr.settle(w, False)
    t.G.events_.update({e["id"]: e for e in events})
    left = list(says)
    rr.Recording.__init__.__defaults__ = (lambda: lambda pcm: left.pop(0) if left else "", *rr.Recording.__init__.__defaults__[1:])
    rr.finish_text.__defaults__ = (lambda: lambda pcm: left.pop(0) if left else "",)
    prompts = []
    gemini.text = lambda c, **k: prompts.append(c) or answer
    return prompts


def on_now(title="EE3331C Lecture", link="https://calendar.google.com/x", **more):
    now = dt.datetime.now().astimezone()
    return {"id": "L", "summary": title, "start": {"dateTime": (now - dt.timedelta(minutes=30)).isoformat()},
            "end": {"dateTime": (now + dt.timedelta(minutes=30)).isoformat()}, "htmlLink": link, "location": "LT7", **more}


def say(*blocks):
    for b in blocks:
        for x in b:
            rr.feed(x)


def lecture(**p):
    r = ln.run({"action": "start", **p})
    assert r.startswith("status=done"), r
    say(rt.talk(3), rt.hush(1), rt.talk(1.5), rt.hush(1))
    return r


def test_a_whole_lecture():
    prompts = fresh(on_now())
    r = lecture()
    assert "ask the others" in r and "this PC only" in r, r
    wait(lambda: TOLD, "the notes")
    told = TOLD[0][0]
    f, = [p for p in dictation.folder(ln.FOLDER).glob("*.md") if "Lasers need gain" in p.read_text(encoding="utf-8")]
    text = f.read_text(encoding="utf-8")
    for want in ("# EE3331C Lecture\n", "[EE3331C Lecture](https://calendar.google.com/x)", "LT7", "## Summary\nLasers need gain.",
                 "## Formulas\n- g = N * sigma", "## Action items & deadlines\n- Hand in", ln.WORDS + "\n\nThe gain of the laser"):
        assert want in text, (want, text)
    assert "Stop taking notes" not in text and "FORMULAS (bullets" in prompts[0] and "stop taking" not in prompts[0].lower()
    assert not list(rr.FOLDER.glob("*")), "the sound and its note are gone"
    assert "The sound is deleted" in told and "Lasers need gain" in told and TOLD[0][1]["asked"]
    # One card, and nothing on a list before the yes.
    assert "CONFIRMATION_PENDING" in told and confirm.pending_title() and not t.G.tasks_, told
    assert not mt._items()[0]["sorted"]
    confirm.resolve(True)
    wait(lambda: t.G.tasks_ and mt._items()[0]["sorted"], "the to-do")
    assert mt._items()[0]["event"] == "L"
    assert private_talk._until > time.monotonic(), "other people's words stay on this PC"
    assert SAVED[0]["text"].startswith("Lasers need gain.") and str(f) in SAVED[0]["text"]
    assert BAR[0][0] == "TAKING NOTES" and "Ask the others" in BAR[0][1] and BAR[1]["title"] and BAR[-1] is None
    assert not dictation.active() and "recording=false" in ln.run({"action": "status"}), ln.run({"action": "status"})
    r = ln.run({"action": "read", "title": "ee3331c"})
    assert "Lasers need gain" in r and "The gain of the laser must" not in r and "source=documents" in r, r


def test_stop_button_reads_the_rest_and_the_sound_can_be_kept():
    fresh(says=[SPEECH, SPEECH + " The very last words."])
    lecture(title="Lasers week 2", kind="meeting")
    assert "already" in ln.run({"action": "start"})
    BAR[1]["set_keep"](True)
    BAR[1]["stop"]()
    wait(lambda: TOLD, "the notes")
    f = max(dictation.folder(ln.FOLDER).glob("*Lasers week 2*.md"))
    text = f.read_text(encoding="utf-8")
    assert "The very last words." in text and "# Lasers week 2" in text and "In your calendar" not in text
    wav, = rr.FOLDER.glob("*.wav")
    assert f"The sound: {wav}" in text and "kept on this PC" in TOLD[0][0] and not rr.leftovers()
    wav.unlink()
    confirm.resolve(False)
    # A no doesn't lose them: "put the action items on my list" still finds these notes.
    assert mt.unsorted(dt.datetime.now().astimezone(), "lasers")


def test_a_typed_stop_keeps_what_is_still_to_be_written_down():
    fresh(says=[SPEECH, SPEECH + " The very last words."])
    import threading
    gate, model = threading.Event(), rr.Recording.__init__.__defaults__[0]()
    rr.Recording.__init__.__defaults__ = (lambda: lambda pcm: gate.wait(10) and model(pcm), *rr.Recording.__init__.__defaults__[1:])
    lecture(title="Slow computer")
    assert dictation.end_by_words("stop taking notes")
    time.sleep(0.3)
    gate.set()
    wait(lambda: TOLD, "the notes")
    f = max(dictation.folder(ln.FOLDER).glob("*Slow computer*.md"))
    assert "The very last words." in f.read_text(encoding="utf-8")
    confirm.resolve(False)


def test_no_model_keeps_everything_until_it_works():
    fresh(on_now(), answer="")
    lecture()
    wait(lambda: TOLD, "the message")
    assert "no model could write" in TOLD[0][0] and "deleted" not in TOLD[0][0]
    (wav, _), = rr.leftovers()
    assert wav.exists() and "waiting_for_notes=1" in ln.run({"action": "status"})
    TOLD.clear()
    gemini.text = lambda c, **k: NOTES
    assert ln.run({"action": "retry"}).startswith("status=started")
    wait(lambda: TOLD, "the second try")
    assert "Lasers need gain" in TOLD[0][0] and not list(rr.FOLDER.glob("*"))
    confirm.resolve(False)


def test_jarvis_was_closed_half_way():
    fresh(on_now(), says=[SPEECH, "And that was all."])
    path = dictation.folder(ln.FOLDER) / "half.md"
    job = {"kind": "class", "title": "Class", "named": False, "started": time.time() - 600, "keep": False, "path": str(path)}
    path.write_text(ln._head(job) + "The first half. ", encoding="utf-8")
    r = rr.Recording("half", job, lambda x: None)
    for b in rt.talk(40):
        r._wav.writeframes(b)
    r._wav.close()                                      # never begun, so nobody listened: what a crash leaves
    rr.save_note(r.path, {**job, "done": 2 * rr.RATE})
    assert ln._make_up_later(asked=False) == 1
    text = path.read_text(encoding="utf-8")
    assert "The first half. The gain" in text and "And that was all." in text and "## Summary" in text, text
    assert not r.path.exists() and not confirm.pending_title(), "no card nobody asked for"
    assert "offer to put them" in TOLD[0][0]


def test_without_a_speech_model_the_live_voice_writes():
    fresh(on_now())
    rr.can_listen_here = lambda: False
    try:
        r = ln.run({"action": "start"})
        assert "not saved" in r and "faster-whisper" in r and not rr.active() and not list(rr.FOLDER.glob("*")), r
        assert dictation.room()
        dictation.feed(SPEECH)
        dictation.feed("and stop")
        dictation.feed("taking notes")
        wait(lambda: TOLD, "the notes")
        assert "Lasers need gain" in TOLD[0][0] and "deleted" not in TOLD[0][0]
        confirm.resolve(False)
        # No notes: found again although there never was a sound file.
        TOLD.clear()
        gemini.text = lambda c, **k: ""
        ln.run({"action": "start"})
        dictation.feed(SPEECH)
        assert ln.run({"action": "stop"}).startswith("status=started")
        wait(lambda: TOLD, "the message")
        gemini.text = lambda c, **k: NOTES
        assert ln._make_up_later(asked=False) == 1 and not rr.leftovers() and "Lasers need gain" in TOLD[-1][0]
    finally:
        rr.can_listen_here = lambda: True


def test_nothing_heard():
    fresh(says=["Hello."])
    lecture()
    ln.run({"action": "stop"})
    wait(lambda: TOLD, "the message")
    assert "hardly anything" in TOLD[0][0] and not list(rr.FOLDER.glob("*")) and not SAVED


def test_a_long_one_is_read_from_the_start():
    prompts = fresh()
    text = "START " + "Some words here. " * 9000 + "END"
    parts = ln._parts(text)
    assert "".join(parts) == text and len(parts) == 3 and max(map(len, parts)) <= ln.PART * 1.2, list(map(len, parts))
    assert ln._write_notes(text, "lecture", "Long") == NOTES and len(prompts) == 4 and "START" in prompts[0] and "END" in prompts[2]


def test_the_right_event():
    now = dt.datetime.now().astimezone()
    def ev(i, a, b, title="Class", **more):
        return {"id": i, "summary": title, "start": {"dateTime": (now + dt.timedelta(minutes=a)).isoformat()},
                "end": {"dateTime": (now + dt.timedelta(minutes=b)).isoformat()}, **more}
    start = now - dt.timedelta(minutes=60)
    fresh(ev("was", -62, -2), ev("next", -1, 60))
    assert mb.during(start, now)["id"] == "was", "not the class that has just begun"
    fresh(ev("a", -60, 0, "Group chat"), ev("b", -30, 0, "Thermodynamics"))
    assert mb.during(start, now, "Thermodynamics week 6")["id"] == "b"
    fresh(ev("x", -60, 0, attendees=[{"self": True, "responseStatus": "declined"}]), ev("y", -300, -55),
          {"id": "d", "summary": "Birthday", "start": {"date": now.date().isoformat()}, "end": {"date": (now.date() + dt.timedelta(1)).isoformat()}})
    assert mb.during(start, now) is None


def test_the_words_can_be_found():
    from memory import documents
    if not hasattr(documents, "blocks"):
        return
    fresh(on_now())
    lecture(title="Find me")
    wait(lambda: TOLD, "the notes")
    confirm.resolve(False)
    f = max(dictation.folder(ln.FOLDER).glob("*Find me*.md"))
    places = {place for place, _p, text in documents.blocks(f) if text.strip()}
    assert any("Formulas" in p for p in places) and any("Everything that was said" in p for p in places), places


def test_the_app_sends_the_room_to_the_file_and_not_to_the_voice_model():
    import threading
    from types import SimpleNamespace
    from unittest import mock
    try:
        import sounddevice  # noqa: F401
    except Exception:                                       # no PortAudio or no sound server (a CI runner)
        sys.modules["sounddevice"] = mock.MagicMock(PortAudioError=type("PortAudioError", (Exception,), {}))
    import main
    fresh(says=[])
    j = main.JarvisLive.__new__(main.JarvisLive)
    j._speaking_lock, j._is_speaking, j._ptt_enabled, j._ptt_held = threading.Lock(), False, False, False
    j.ui, sent = SimpleNamespace(muted=False, write_log=lambda x: None), []
    j._forward_phone_audio, j._desk_mic = sent.append, lambda: None
    j._dashboard = SimpleNamespace(phone_wake_wanted=lambda: False, phone_duplex=lambda: False)
    j._loop = object()
    chunk = {"data": b"\1\0" * 1600}
    j._relay_chunk(chunk)
    assert len(sent) == 1, "nothing is recorded: as always"
    ln.run({"action": "start"})
    rec = rr.current()
    try:
        j._relay_chunk(chunk)                               # the phone is the microphone
        j.ui.muted = True
        j._relay_chunk(chunk)                               # muted: not recorded and not sent
        j.ui.muted = False
        wait(lambda: rec.samples == 1600, "the sound")
        assert len(sent) == 1
        j._is_speaking = True
        assert not j._record_room(b"") and not j._room_talk("x"), "Jarvis's own voice is not the lecture"
        j._ptt_enabled = j._ptt_held = True
        j._is_speaking = False
        assert not j._record_room(b""), "the talk key is held: this is for Jarvis"
        assert j._last_user_speech, "it doesn't fall asleep"
    finally:
        j._on_text_command("stop taking notes")
    wait(lambda: TOLD, "the message")
    assert not rr.active()


class Phone:
    """An assistant with a linked phone, and what that phone was asked."""

    def __init__(self, abilities=("lecture_notes",), carried=True, ok=True):
        self.asked, self.carried, self.ok = [], carried, ok
        self._dashboard = self
        self.abilities = list(abilities)

    def phone_info(self): return {"name": "phone", "abilities": self.abilities}
    def _phone_audio_routed(self): return self.carried

    def call_phone_sync(self, action, args, timeout):
        self.asked.append((action, args))
        return {"ok": self.ok, "text": "Recording this lecture. Ask the others if they are fine with it."}


def with_phone(p, body):
    old = addons.assistant
    addons.assistant = lambda: p
    try:
        return body()
    finally:
        addons.assistant = old


def test_through_the_phone_it_records_on_the_phone():
    fresh()
    p = Phone()
    r = with_phone(p, lambda: ln.run({"action": "start", "title": "Lasers", "keep_audio": False}))
    assert "on the phone" in r and p.asked == [("lecture_notes", {"action": "start", "title": "Lasers", "keep_sound": False})], (r, p.asked)
    assert not rr.active() and not dictation.active()
    assert "on the phone" in with_phone(p, lambda: ln.run({"action": "stop"})) and p.asked[-1][1] == {"action": "stop"}
    assert "status=failed" in with_phone(Phone(ok=False), lambda: ln.run({"action": "start"}))
    assert "no phone" in with_phone(Phone(abilities=()), lambda: ln.run({"action": "start", "where": "phone"}))
    # At the desk, with an older phone app, or when the user says "on the PC": here, as before.
    for q, more in ((Phone(carried=False), {}), (Phone(abilities=()), {}), (Phone(), {"where": "pc"})):
        r = with_phone(q, lambda: ln.run({"action": "start", **more}))
        assert "this PC only" in r and not q.asked, r
        with_phone(q, lambda: ln.run({"action": "stop"}))
        assert not q.asked
        wait(lambda: TOLD and not ln._session, "the end")
        TOLD.clear()


def phoned(**more):
    now = time.time()
    return {"id": "1", "kind": "lecture", "title": "", "started": now - 1200, "ended": now - 60, "words": SPEECH.strip(), "notes": NOTES, **more}


def test_a_lecture_from_the_phone_lands_with_the_others():
    prompts = fresh(on_now(), answer="")
    d = phoned()
    assert ln.from_phone(d)
    wait(lambda: TOLD, "the message")
    f = max(dictation.folder(ln.FOLDER).glob("*(phone)*.md"), key=lambda p: p.stat().st_mtime)
    text = f.read_text(encoding="utf-8")
    for want in ("# EE3331C Lecture\n", "In your calendar", "## Formulas\n- g = N * sigma", ln.WORDS + "\n\nThe gain of the laser"):
        assert want in text, (want, text)
    assert not prompts, "the phone's notes are used as they are"
    assert "phone" in TOLD[0][0] and TOLD[0][1]["level"] == "low" and not confirm.pending_title() and "offer to put them" in TOLD[0][0]
    # The answer got lost: the phone sends it again.
    n = len(list(dictation.folder(ln.FOLDER).glob("*.md")))
    assert ln.from_phone(d)
    time.sleep(0.2)
    assert len(TOLD) == 1 and n == len(list(dictation.folder(ln.FOLDER).glob("*.md")))
    assert "Lasers need gain" in ln.run({"action": "read", "title": "ee3331c"})


def test_a_phone_without_a_key_leaves_the_notes_to_the_pc():
    prompts = fresh(answer="")
    ln.from_phone(phoned(title="Optics ../../x", notes="", kind="nonsense", started=time.time() - 5000))
    wait(lambda: TOLD, "the message")
    assert "could not" in TOLD[0][0] or "no model" in TOLD[0][0], TOLD
    (sound, job), = rr.leftovers()
    assert job["kind"] == "lecture" and dictation.folder(ln.FOLDER) == __import__("pathlib").Path(job["path"]).parent
    gemini.text = lambda c, **k: prompts.append(c) or NOTES
    assert ln._make_up_later(asked=False) == 1 and not rr.leftovers() and "FORMULAS (bullets" in prompts[-1]
    for bad in ({"words": ""}, {"started": 0}, {"started": time.time() + 9e6}):
        try:
            ln.from_phone(phoned(**bad))
            raise AssertionError(bad)
        except ValueError:
            pass


def test_outside_text_cannot_start_a_recording():
    from core import injection_guard as ig
    assert ig.RISKY["lecture_notes"]({}, "start") and not ig.RISKY["lecture_notes"]({}, "stop")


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
