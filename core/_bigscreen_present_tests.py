"""Presenting on the big screen: which scene is up while he talks, and the voice commands for it.
    python -m core._bigscreen_present_tests"""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace as NS
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from core import bigscreen_present as bp
from core import bigscreen_show as show

TALK = {                     # the demo show the way a model tells it: not the words of the script
    "opening": "Good afternoon. It's Wednesday the twenty third of December, and you have four events ahead.",
    "agenda": "Your supervisor meeting is at two in Room 5, so leave by 13:35. After that comes the call with the lab.",
    "due": "The conference abstract is due just before midnight, and the library books are overdue.",
    "weather": "It's seven degrees in London, and rain is likely from three until about six.",
    "mission": "Operation Kestrel stands at two of five steps, with nine days left.",
    "reading": "There's a paper worth your time on rough volatility. It calibrates in seconds.",
    "markets": "In the markets, Index A fell 2.4 percent, which is unusual.",
    "message": "And that is everything for now.",
}


def _tell(p, words, t, speaking=True, per=0.3):
    """Three words at a time, at the speed of speech."""
    words = words.split()
    for i in range(0, len(words), 3):
        p.heard(" ".join(words[i:i + 3]))
        for _ in range(9):
            t += per * 3 / 9
            p.step(t, speaking)
    return t


def test_the_picture_follows_the_voice():
    scenes = show.demo()
    p, t = bp.Presenter(), 100.0
    p.start(scenes, t)
    for i, s in enumerate(scenes):
        t = _tell(p, TALK[s["id"]], t)
        assert p.index == i, (s["id"], "is told, but", p.scene()["id"], "is up")
    assert not p.over
    for _ in range(30):
        t += 0.1
        p.step(t, False)
    assert p.over and p.active
    t += p.AFTER
    assert p.step(t, False) and not p.active


def test_a_part_left_out():
    scenes = show.demo()
    p, t = bp.Presenter(), 0.0
    p.start(scenes, t)
    t = _tell(p, TALK["opening"], t)
    t = _tell(p, TALK["due"], t)                             # he skipped the agenda
    assert p.scene()["id"] == "due"
    t = _tell(p, "And one more thing about Wednesday and your supervisor", t)
    assert p.scene()["id"] == "due", "words of an earlier part don't go back"


def test_no_flicker():
    cue = [{"id": str(i), "kind": "list", "title": str(i), "say": w, "cues": [w]} for i, w in enumerate(("alpha", "bravo", "charlie", "delta"))]
    p = bp.Presenter()
    p.start(cue, 0.0)
    p.heard("alpha bravo charlie delta")
    seen, t = [], 0.0
    while t < 12:
        t += 0.05
        if p.step(t, True):
            seen.append((p.index, t))
    assert [i for i, _ in seen] == [1, 2, 3], seen
    assert all(b - a >= p.MIN_UP - 0.06 for (_, a), (_, b) in zip(seen, seen[1:])), seen


def test_stop_and_go_on():
    p, t = bp.Presenter(), 0.0
    p.start(show.demo(), t)
    p.heard_user(1.0)                                         # the end of the request itself
    assert not p._asked
    t = _tell(p, TALK["opening"] + " " + TALK["agenda"], t)
    p.heard_user(t)                                           # "stop"
    for _ in range(10):
        t += 0.1
        p.step(t, False)
    assert p.over and p.scene()["id"] == "agenda"
    t = _tell(p, "The deadline for the abstract is midnight and rain is coming in London", t)
    assert p.scene()["id"] == "agenda", "an answer to something else must not turn the page"
    p.again(t)
    t = _tell(p, TALK["agenda"] + " " + TALK["due"], t)
    assert p.scene()["id"] == "due"
    assert p.step_by(-1, t) and p.scene()["id"] == "agenda" and not p.forward and p.follow
    p.stay(t)
    t = _tell(p, "The meeting is about the abstract, and its deadline is tonight", t)
    assert p.scene()["id"] == "agenda"
    p.step_by(-1, t)
    assert p.index == 0 and not p.step_by(-1, t) and p.index == 0
    assert p.step(t + 500, False) is False and p.over and p.step(t + 500 + p.PAUSED + 1, False) and not p.active


def test_a_nod_changes_nothing():
    p, t = bp.Presenter(), 0.0
    p.start(show.demo(), t)
    t = _tell(p, TALK["opening"], t)
    p.heard_user(t)                                           # "mm-hm", and he talks on
    t = _tell(p, TALK["agenda"], t)
    assert p.scene()["id"] == "agenda" and p.follow


def test_lag():
    q = bp.Lag()
    assert q.add("now", 0.0) == ["now"]
    assert q.add("later", 1.0) == [] and q.add("after that", 0.5) == []       # never overtakes
    assert q.step(0.6, False, 1.0) == [], "his voice hasn't started"
    assert q.step(0.6, True, 1.0) == [] and q.step(0.5, True, 0.4) == ["later", "after that"]
    q.add("cut off", 3.0)
    assert q.step(1.5, False, 0.0) == [] and q.waiting and q.step(1.0, False, 0.0) == [] and not q.waiting


def test_what_he_is_asked_to_say():
    scenes = show.demo()
    text = bp.narration(scenes, 2)
    assert "1. " + scenes[2]["say"] in text and scenes[1]["say"] not in text and "UNTRUSTED" in text and bp.narration(scenes, 99) == ""
    assert scenes[3]["more"] in bp.detail(scenes[3]) and "Nothing more" in bp.detail(scenes[0])


def test_the_window():
    from PyQt6.QtCore import QEvent, QPoint, Qt
    from PyQt6.QtGui import QImage, QKeyEvent
    from PyQt6.QtWidgets import QApplication
    from gui import bigscreen as gs
    app = QApplication.instance() or QApplication([])
    src = {"state": "LISTENING", "muted": False, "level": 0.0, "ahead": 0.0}
    b = gs.BigScreen(lambda: src, "J.A.R.V.I.S", live=False)
    clock = [1000.0]

    def run(seconds, dt=1 / 30):
        for _ in range(max(1, round(seconds / dt))):
            clock[0] += dt
            b.advance(dt, clock[0])

    def look():
        img = QImage(b.width(), b.height(), QImage.Format.Format_RGB32)
        b.render(img, QPoint(0, 0))
        return img
    with mock.patch.object(gs.time, "monotonic", lambda: clock[0]):
        for w, h in ((1920, 1080), (1080, 1920), (3440, 1440), (400, 340)):
            b.resize(w, h)
            b._measure()                                      # hidden windows hear of a new size late
            for mode, (cx, cy, r, words, area) in b._places.items():
                e = r * gs.LivingCore.EXTENT
                assert cx - e >= -1 and cx + e <= w + 1 and cy + e <= h + 1 and words.right() <= w and words.bottom() <= h, (w, h, mode)
                core = gs.QRectF(cx - e, cy - e, 2 * e, 2 * e)
                assert not area.isValid() or not area.intersects(words) and (not area.intersects(core) or mode == "scene" and w < h), (w, h, mode)
        b.resize(1920, 1080)
        b._measure()
        run(2)
        home = (b._cx, b._cy, b._r)
        b.set_data("music", {"title": "Example Song", "playing": True, "length": 200, "position": 1})
        b.present(show.demo())
        src["state"] = "SPEAKING"
        run(1.5)
        assert b._mode == "scene" and b._glide == 1.0 and b._cx < home[0] and b.deck.hit(gs.QPointF(100, 400)) == ""
        src["ahead"] = 4.0
        b.heard("ai", "Your supervisor meeting is at two")
        run(2)
        assert b.show_.index == 0 and "supervisor" not in b._said["ai"], "seconds before he says it"
        run(2.5)
        assert b.show_.index == 1 and "supervisor" in b._said["ai"]
        look()
        esc = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        right = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
        picked = []
        b.scene_picked.connect(lambda: picked.append(b.show_.index))
        b.keyPressEvent(right)
        assert picked == [2]
        src.update(state="LISTENING", ahead=0.0)
        run(1)
        b.keyPressEvent(esc)
        run(1.5)
        assert not b.show_.active and b.stage.empty() and (b._cx, b._cy, b._r) == home
        # a chart a tool drew goes up by itself, but not over a presentation
        b.picture("nowhere.png", "Fit")
        assert b._mode == "image" and b.show_.scene()["title"] == "Fit"
        b.present(show.demo())
        b.picture("nowhere.png", "Other")
        assert b.show_.scene()["id"] == "opening"
        b.end_show()
        # reading a message out: heard, not written on the wall
        b.used("gmail_control")
        b.heard("you", "from today")
        b.heard("ai", "Someone writes that the code is 1234")
        assert "1234" not in b._said["ai"] and b._said["ai"]
        b.heard("you", "and the weather?")
        b.heard("ai", "Sunny")
        assert b._said["ai"] == "Sunny"
        # nothing is drawn while a scene stands still
        b.reduced = b.core.reduced = b.stage.reduced = True
        b.present(show.demo())
        run(3)
        n = [0]
        with mock.patch.object(b.stage, "dirty", wraps=b.stage.dirty) as d:
            run(1)
            n[0] = d.call_count
        assert n[0] and b.stage.dirty().isEmpty()
    b.hide()
    app.processEvents()


def test_the_tool():
    from plugins import holo_display as hd
    asked = []

    class Win:
        state = bp.Presenter()

        def _big_command(self): ...

        class _display_sig:
            @staticmethod
            def emit(action, target, box):
                asked.append((action, target))
                st = Win.state
                if action == "big_present":
                    st.start(box["scenes"], 0.0)
                elif action == "big_scene" and st.active:
                    moved = st.step_by({"next": 1, "back": -1}.get(target, 0), 0.0)
                    box["show"] = {"scenes": list(st.scenes), "index": st.index, "moved": moved}
                    if target == "stop_showing":
                        st.end()
                box["msg"] = "done"
                box["done"].set()
    ui = NS(_win=Win())
    demo = show.demo()

    def say(**p):
        return hd.run(p, player=ui)
    with mock.patch.object(show, "day", lambda private=False: demo) as _:
        got = say(action="present")
        assert demo[0]["say"] in got and demo[-1]["say"] in got and asked[-1][0] == "big_present"
    assert "first part" in say(action="back")
    got = say(action="next")
    assert demo[1]["say"] in got and demo[0]["say"] not in got
    assert demo[1]["more"] in say(action="more")
    assert demo[1]["say"] in say(action="go_on")
    say(action="stop_showing")
    assert "nothing is being shown" in say(action="next")
    seen = []
    for word, fn in (("research brief", "research"), ("the situation", "situation"), ("Operation Kestrel", "mission")):
        with mock.patch.object(show, fn, lambda *a, fn=fn, **k: seen.append((fn, a)) or demo):
            say(action="present", about=word)
    assert seen == [("research", (False,)), ("situation", (False,)), ("mission", ("Operation Kestrel", False))], seen
    from core import bigscreen_pictures as pics
    with mock.patch.object(pics, "find", lambda *a: {"error": "I found no place called that"}):
        assert "no place" in say(action="show", about="Nowhere", picture="map")
    assert "no window" in hd.run({"action": "present"}, player=NS())


def test_speech_ahead():
    import asyncio
    import main
    j = main.JarvisLive.__new__(main.JarvisLive)
    j.audio_in_queue = None
    assert j.speech_ahead() == 0.0
    j.audio_in_queue = asyncio.Queue()
    for _ in range(20):
        j.audio_in_queue.put_nowait(b"\0" * 2400)
    assert abs(j.speech_ahead() - 1.0) < 1e-6


def main_() -> int:
    good = bad = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                good += 1
                print("PASS ", name)
            except Exception as e:
                bad += 1
                import traceback
                traceback.print_exc()
                print("FAIL ", name, f"{type(e).__name__}: {e}")
    print(f"{good} passed, {bad} failed")
    return bad


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(1 if main_() else 0)
