"""
Self-test for the trust/reliability track: wake second stage, guest privacy,
and the "who am I talking to" answer.

    python -m core._guard_tests

No network, no microphone, no model download: faster-whisper is replaced by
fakes (the real transcribe path is covered by `make_whisper_verifier`'s own
contract), and the speaker verdict is faked.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402

from core import guest_guard as gg, speaker_id as sid, wake_verify as wv, wake_word as ww  # noqa: E402

_ok = _fail = 0
_failures: list = []


def check(name, cond, detail=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        _failures.append(name)
        print(f"  FAIL  {name}   {detail}")


def section(t):
    print(f"\n-- {t}")


class _Seg:
    def __init__(self, text):
        self.text = text


class _FakeWhisper:
    def __init__(self, text, delay=0.0):
        self.text, self.delay = text, delay

    def transcribe(self, samples, **kw):
        time.sleep(self.delay)
        return [_Seg(self.text)], None


def test_fuzzy():
    section("heard_jarvis fuzzy matching")
    check("accepts one-letter slips", all(ww.heard_jarvis(t) for t in
          ("hey yarvis", "Charvis?", "hey jarvice", "jarvist")))
    check("rejects look-alike words", not any(ww.heard_jarvis(t) for t in
          ("customer service", "harvest time", "marvin", "nervous", "garbage", "")))


def test_verifier():
    section("lazy verifier")
    audio = np.zeros(24000, dtype=np.int16)
    import threading
    gate = threading.Event()
    v = wv.LazyVerifier(loader=lambda: (gate.wait(2), _FakeWhisper("hey jarvis"))[1], logger=lambda m: None)
    first = v(audio)
    gate.set()
    check("first call returns None (don't hold the wake) and starts loading", first is None)
    for _ in range(100):
        if v.state == "ready":
            break
        time.sleep(0.01)
    check("model loads on a worker thread", v.state == "ready")
    check("then confirms 'jarvis'", v(audio) is True)
    check("check is fast with a fake (latency measured)", v.last_ms < 100, f"{v.last_ms:.1f} ms")

    v2 = wv.LazyVerifier(loader=lambda: _FakeWhisper("customer service"), logger=lambda m: None)
    v2.warm(); time.sleep(0.1)
    check("rejects a different word", v2(audio) is False)

    def boom():
        raise ImportError("no faster_whisper")
    v3 = wv.LazyVerifier(loader=boom, logger=lambda m: None)
    v3.warm(); time.sleep(0.1)
    check("failed load: state failed, wake allowed (None)", v3.state == "failed" and v3(audio) is None)

    v4 = wv.LazyVerifier(loader=lambda: _FakeWhisper("no", delay=0.05), logger=lambda m: None, max_s=0.01)
    v4.warm(); time.sleep(0.1)
    for _ in range(wv.MAX_STRIKES):
        v4(audio)
    check("too-slow checks switch themselves off", v4(audio) is None)

    t0 = time.monotonic()
    slow = wv.LazyVerifier(loader=lambda: (time.sleep(0.5), _FakeWhisper("x"))[1], logger=lambda m: None)
    slow(audio)
    check("a slow model load never blocks the caller", time.monotonic() - t0 < 0.2)


def test_detector_modes():
    section("detector uses it in strict (and optionally normal) mode")
    def run(sens, **kw):
        calls = []
        s = ww.WakeSettings(**{**ww.load_settings({"sensitivity": sens}).__dict__, "telemetry": False, **kw})
        d = ww.WakeWordDetector(lambda: calls.append(1), settings=s, logger=lambda m: None)
        d._remember(np.zeros(1280, dtype="int16"))
        for i, sc in enumerate([0.0, 0.95, 0.99, 0.99, 0.99, 0.0]):
            d.process_score(sc, 1000 + i * 0.08)
        return calls
    ww.set_verifier(lambda a, sr: False)
    try:
        check("strict rejects", run("strict") == [])
        check("normal ignores the verifier by default", run("normal") == [1])
        check("normal uses it with verify_always", run("normal", verify_always=True) == [])
        check("verify off lets strict through", run("strict", verify=False) == [1])
        check("load_settings reads verify_always", ww.load_settings({"verify_always": "true"}).verify_always is True)
    finally:
        ww.set_verifier(None)


def _fake_speaker(label, enrolled=True, age=1.0, score=0.3):
    sid.is_enrolled = lambda: enrolled
    sid.last_speaker = lambda: (label, time.time() - age, score)
    sid.recent_label = lambda within=3.0: label if time.time() - (time.time() - age) <= within else "unknown"


def test_guest_gate():
    section("guest privacy gate")
    orig = (sid.is_enrolled, sid.last_speaker, sid.recent_label, gg._cfg)
    gg._cfg = lambda: {}
    try:
        _fake_speaker("other")
        r = gg.check("gmail_control", {"action": "read"})
        check("guest: email reading refused politely", r and "private to" in r and "Yugam" in r, str(r))
        r = gg.check("send_message", {})
        check("guest: outward action refused", r and "needs" in r)
        check("guest: general tools allowed", gg.check("weather_report") is None and gg.check("web_search") is None)
        check("guest: a tool nobody decided about is refused", gg.check("written_next_week") is not None)
        for t in ("home_watch", "file_finder", "personal_knowledge", "sleep_log", "phone_files", "routines"):
            check(f"guest: {t} blocked", gg.check(t) is not None)
        check("guest: no tool is on two lists", not (gg.OPEN & (gg.PRIVATE | gg.OUTWARD) or gg.PRIVATE & gg.OUTWARD))
        for t in ("recall_memory", "calendar_control", "money_tracker", "notes", "phone_messages",
                  "file_controller", "whatsapp_message", "home_assistant"):
            check(f"guest: {t} blocked", gg.check(t) is not None)
        _fake_speaker("owner")
        check("owner: everything allowed", gg.check("gmail_control") is None and gg.check("send_message") is None)
        _fake_speaker("unknown")
        check("unsure verdict never locks the owner out", gg.check("gmail_control") is None)
        _fake_speaker("other", enrolled=False)
        check("not enrolled: behaves as before", gg.check("gmail_control") is None)
        _fake_speaker("other", age=60)
        check("stale guest verdict expires", gg.check("gmail_control") is None)
        _fake_speaker("other")
        gg._cfg = lambda: {"enabled": False}
        check("setting off: allowed", gg.check("gmail_control") is None)
        gg._cfg = lambda: {"allow": "notes", "block": "web_search"}
        check("allow/block lists", gg.check("notes") is None and gg.check("web_search") is not None)
        gg._cfg = lambda: {}
        gg.note_turn("other"); _fake_speaker("unknown")
        check("pipeline turn verdict counts", gg.check("gmail_control") is not None)
        gg.note_turn("owner")
        check("...and clears when the owner speaks", gg.check("gmail_control") is None)
        gg.note_turn(None)
    finally:
        sid.is_enrolled, sid.last_speaker, sid.recent_label, gg._cfg = orig


def test_locked_phone():
    section("a locked phone")
    from core import confirm
    orig = (gg.phone_lock, gg._cfg)
    loud, quiet = (np.ones(1600, np.int16) * 3000).tobytes(), (np.ones(1600, np.int16) * 50).tobytes()
    home = {"action": "home", "place": "Singapore"}
    lamp, door = {"target": "Desk lamp"}, {"target": "front door"}
    try:
        gg._cfg = lambda: {}
        gg.phone_lock = lambda: ""
        gg.note_input("spoken")
        check("open phone: nothing held back", gg.check("gmail_control", {}, "unknown") is None)
        gg.phone_lock = lambda: "unlock"
        for who in ("owner", "unknown", "other"):
            check(f"unlock first, whoever speaks ({who})", all(gg.check(t, {}, who) == gg.LOCKED_TEXT for t in
                  ("gmail_control", "send_message", "open_app", "computer_control", "a_tool_of_tomorrow")))
        check("harmless things stay open", all(gg.check(t, a, "unknown") is None for t, a in (
              ("web_search", {}), ("weather_report", {}), ("home_assistant", lamp), ("world_clock", {}),
              ("computer_settings", {"action": "volume_up"}), ("phone_control", {"action": "flashlight"}))))
        check("the other half of those tools doesn't", all(gg.check(t, a, "unknown") for t, a in (
              ("home_assistant", door), ("world_clock", home), ("computer_settings", {"action": "restart"}),
              ("phone_control", {"action": "call"}))))
        gg._cfg = lambda: {"enabled": False}
        check("holds with guest privacy switched off", gg.check("gmail_control", {}, "unknown") == gg.LOCKED_TEXT)
        gg._cfg = lambda: {}

        gg.phone_lock = lambda: "voice"
        check("my voice: the owner may", gg.check("gmail_control", {}, "owner") is None)
        check("my voice: unsure is not enough", gg.check("gmail_control", {}, "unknown") == gg.LOCKED_TEXT)

        gg.phone_lock = lambda: "unlock"
        done = []
        confirm.bind(lambda *a, **k: None, lambda *a, **k: None)
        confirm.request("t", "Send a message", "", lambda: done.append(1) or "ok")
        confirm._pending.grace = 0
        check("a spoken yes needs the unlock too", confirm.hear("yes") is None and confirm.pending_title() != "")
        confirm._heard.clear()
        check("a no doesn't", confirm.hear("no, cancel that") is False and confirm.pending_title() == "" and not done)
        confirm.request("t", "Send a message", "", lambda: done.append(1) or "ok")
        confirm._pending.grace = 0
        gg.phone_lock = lambda: ""
        check("after the unlock yes counts", confirm.hear("yes") is True)
        confirm.resolve(False)
        gg.phone_lock = lambda: "unlock"

        gg.note_input("typed")
        check("typed at the PC: not held back", gg.check("gmail_control", {}, "unknown") is None)
        for _ in range(20):
            gg.note_phone_sound(quiet)
        check("a quiet room changes nothing", gg.check("gmail_control", {}, "unknown") is None)
        for _ in range(4):
            gg.note_phone_sound(loud)
        check("speech does, before its words arrive", gg.check("gmail_control", {}, "unknown") == gg.LOCKED_TEXT)
        gg.note_input("app")
        check("the app's note on a spoken request frees nothing", gg.check("gmail_control", {}, "unknown") == gg.LOCKED_TEXT)
        gg._spoken_at -= 60
        check("a briefing the app starts isn't held back", gg.check("gmail_control", {}, "unknown") is None)
    finally:
        gg.phone_lock, gg._cfg = orig
        gg._typed_at = gg._spoken_at = gg._app_at = -1e9


def test_phone_says_locked():
    section("the phone's word on its lock")
    from dashboard.server import DashboardServer
    d = DashboardServer.__new__(DashboardServer)
    d._audio_out = {}
    check("no phone: open", d.phone_lock() == "")
    d._audio_out = {1: {}, 2: {"lock": "voice"}}
    check("one phone wants the voice", d.phone_lock() == "voice")
    d._audio_out[1]["lock"] = "unlock"
    check("the stricter one counts", d.phone_lock() == "unlock")


def test_prompt_and_who():
    section("prompt block and 'who' query")
    b = (Path(__file__).resolve().parent / "prompt.txt").read_bytes()
    check("prompt keeps CRLF only", b.count(b"\n") == b.count(b"\r\n") and b"[GUEST]" in b)
    from plugins import voice_profile as vp
    orig = (sid.is_enrolled, sid.last_speaker)
    try:
        sid.is_enrolled = lambda: False
        check("who: not enrolled says so", "learn my voice" in vp.run({"action": "who"}))
        sid.is_enrolled = lambda: True
        sid.last_speaker = lambda: ("owner", time.time() - 2, 0.71)
        out = vp.run({"action": "who"})
        check("who: owner verdict with score", "owner" in out and "0.71" in out, out)
        sid.last_speaker = lambda: ("other", time.time() - 2, 0.12)
        check("who: other verdict", "not the owner" in vp.run({"action": "who"}))
        sid.last_speaker = lambda: ("unknown", 0.0, 0.0)
        check("who: nobody recent", "nobody_recent" in vp.run({"action": "who"}))
    finally:
        sid.is_enrolled, sid.last_speaker = orig


def main() -> int:
    for t in (test_fuzzy, test_verifier, test_detector_modes, test_guest_gate, test_locked_phone, test_phone_says_locked, test_prompt_and_who):
        try:
            t()
        except Exception as e:
            import traceback
            traceback.print_exc()
            check(f"{t.__name__} ran without raising", False, repr(e))
    print(f"\n{'=' * 56}\n{_ok} passed, {_fail} failed")
    for n in _failures:
        print(f"   - {n}")
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
