"""
Self-tests for whose turn it is: when a sentence is over, when a reply may start, what
happens when Jarvis is talked over, and speech meant for somebody else.

    python -m core._turn_tests

The real JarvisLive.run() and core/voice_rules.Listener; the socket, the sound card, the
recogniser and the voice print are stand-ins. No network, key, microphone or screen.
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import numpy as np

from core import _session_tests as st
from core import addressee, manners, stop_words, voice_rules
from providers import stt_turn
from core import voicectl

# These tests compare the exact audio Jarvis plays. Quiet hours (23:00 to 07:00 by the machine's clock) lower his
# volume, which made the suite fail whenever CI ran at night. The clock must not matter here.
mock.patch.object(voicectl, "quiet_active", lambda *a, **k: False).start()

main, msg, content = st.main, st.msg, st.content
MODEL_A, MODEL_B = st.MODEL_A, st.MODEL_B
VOICE = b"\x01\x02" * 2400              # 100 ms of Jarvis


# ── when a sentence is over ──────────────────────────────────────────────────

def test_waits_follow_the_words():
    n = stt_turn.silence_needed
    # What Whisper base.en really made of synthetic voices that stopped half way.
    for t in ("Open Spotify and", "What I want you to do is", "Set a timer for...", "Let me think.",
              "I was thinking that maybe we could.", "Send a message to Rahul saying.", "Can you find the"):
        assert n(t) >= stt_turn.NUMBER_MS, t
    for t in ("Open Spotify.", "Turn that off.", "What's that for?", "Turn it on.", "Yes", "No."):
        assert n(t) == stt_turn.QUICK_MS, t


def test_the_phone_app_agrees():
    """core/turn_cases.json is also read by the phone's TurnTakingTest."""
    c = json.loads((Path(__file__).with_name("turn_cases.json")).read_text(encoding="utf-8"))
    for key, ms in (("quick", stt_turn.QUICK_MS), ("normal", stt_turn.NORMAL_MS),
                    ("number", stt_turn.NUMBER_MS), ("hold", stt_turn.HOLD_MS)):
        for t in c[key]:
            assert stt_turn.silence_needed(t) == ms, t
    for t in c["stop"]:
        assert stop_words.is_stop_phrase(t), t
    for t in c["not_stop"]:
        assert not stop_words.is_stop_phrase(t), t


class Vad:
    def feed(self, x):
        return bool(np.any(x))


def converse(parts, scale=1.0, took=0.2, **kw):
    """parts: ('s', ms, words) or ('q', ms). Returns (rule texts, turn ends as
    (words, lost, ms of silence before it ended), listener)."""
    clock, words, rules, ends = [0.0], [""], [], []

    def transcribe(_audio):
        return words[0]
    lis = voice_rules.Listener(
        rules.append, transcribe, Vad(), clock=lambda: clock[0], threaded=False,
        on_end=lambda t, lost, at: ends.append((t, lost, round((clock[0] - at) * 1000))),
        patience=lambda: scale, **kw)
    for part in parts:
        if part[0] == "s":
            words[0] = part[2]
        elif part[0] == "gap":              # the microphone was not sent at all
            clock[0] += part[1] / 1000
            continue
        for _ in range(part[1] // 20):
            clock[0] += 0.02
            lis.feed((np.ones(320, np.int16) * (900 if part[0] == "s" else 0)).tobytes())
    return rules, ends, lis


def test_finished_is_quick_and_unfinished_is_not():
    _, ends, _ = converse([("s", 900, "Open Spotify."), ("q", 3000)], 1.5)
    assert len(ends) == 1 and ends[0][0] == "Open Spotify." and 660 <= ends[0][2] <= 720, ends
    _, ends, _ = converse([("s", 900, "Open Spotify and"), ("q", 1500), ("s", 700, "play some jazz."), ("q", 3000)], 1.5)
    assert [e[0] for e in ends] == ["Open Spotify and play some jazz."], ends
    _, ends, _ = converse([("s", 900, "Open Spotify and"), ("q", 4000)], 1.5)
    assert 2380 <= ends[0][2] <= 2460, ends
    _, ends, _ = converse([("s", 900, ""), ("q", 3000)])            # nothing recognisable
    assert ends[0][0] == "" and 780 <= ends[0][2] <= 840, ends


def test_a_gap_between_words_is_not_an_end():
    rules, ends, _ = converse([("s", 600, "Turn on."), ("q", 340), ("s", 600, "Turn on the AC."), ("q", 900)])
    assert rules == ["Turn on the AC."] and len(ends) == 1, (rules, ends)


def test_long_and_interrupted_listening():
    rules, ends, _ = converse([("s", 12000, "and that is the story."), ("q", 1500)])
    assert not rules and ends[0][:2] == ("and that is the story.", True), ends
    # Cut off by Jarvis talking: the old half must not be glued to the new sentence.
    _, ends, _ = converse([("s", 600, "What is"), ("q", 300), ("gap", 5000), ("s", 600, "Stop it."), ("q", 900)])
    assert [e[0] for e in ends] == ["Stop it."], ends


def test_threads_and_talking():
    ends = []
    lis = voice_rules.Listener(lambda t: None, lambda a: "Open Spotify.", Vad(),
                               on_end=lambda *a: ends.append(a))
    loud, quiet = (np.ones(1024, np.int16) * 900).tobytes(), bytes(2048)
    for i in range(24):
        lis.feed(loud if i < 10 else quiet)
        time.sleep(0.064)
        if i == 8:
            assert lis.talking()
    assert ends and ends[0][0] == "Open Spotify." and not lis.talking(), ends


def test_server_wait_is_only_the_backup():
    for level in manners.PATIENCES:
        alone = manners.live_patience(level)["silence_ms"]
        behind = manners.live_patience(level, local_turns=True)["silence_ms"]
        assert alone < behind <= 3000


# ── the conversation loop ────────────────────────────────────────────────────

class Local:
    """Stands in for voice_rules._Loading."""
    def __init__(self, busy=False):
        self.busy, self.ready, self.settled = busy, True, threading.Event()
        self.settled.set()

    def talking(self): return self.busy
    def feed(self, pcm): ...
    def words(self, pcm): return ""


class Session(st.Session):
    def __init__(self, *script):
        super().__init__(*script)
        self.mic = []

    async def send_realtime_input(self, **kw):
        self.mic.append("end" if kw.get("audio_stream_end") else kw["audio"].data)


class Speaker(st.FakeStream):
    """Plays in real time like a sound card with a 200 ms buffer, and can be aborted."""
    def __init__(self, *a, **kw):
        self.active, self.free_at, self.heard, self.latency = True, 0.0, bytearray(), 0.2
        Speaker.last = self

    def start(self): self.active = True

    def abort(self):
        self.active = False
        unplayed = int(max(0.0, self.free_at - time.monotonic()) * 24000) * 2
        if unplayed:
            del self.heard[-unplayed:]
        self.free_at = 0.0

    def write(self, data):
        if not self.active:
            raise RuntimeError("Stream is stopped")
        now = time.monotonic()
        self.free_at = max(self.free_at, now) + len(data) / 48000
        self.heard += data
        while self.free_at - time.monotonic() > 0.2:
            if not self.active:
                raise RuntimeError("Stream is stopped")
            time.sleep(0.005)


def run(sess, until, prepare=None, local=None, stream=st.FakeStream, more=(), **kw):
    Speaker.last = st.NS(heard=b"")         # not the one of the test before

    def prep(j):
        j._voice_rules = local or Local()
        j._aec = None
        j._voice_id = None
        if prepare:
            prepare(j)
    j, opened, ok = st.drive([sess, *more], until, stream=stream, prepare=prep, **kw)
    assert ok, "did not get there"
    return j, opened


def after(holder, fn, delay=0.0):
    async def step():
        await asyncio.sleep(delay)
        fn(holder[0])
        await asyncio.sleep(0.05)
    return step


def test_the_end_goes_out_after_the_sound():
    h = []
    s = Session(after(h, lambda j: (j._queue_mic({"data": b"ab"}), j._local_end("What time is it?", False, time.monotonic()))))
    run(s, lambda j, o: "end" in s.mic, h.append)
    assert s.mic == [b"ab", "end"], s.mic


def test_microphone_that_closes_ends_the_turn():
    h = []
    s = Session(after(h, lambda j: j._queue_mic({"data": b"ab"})))
    t0 = time.monotonic()
    run(s, lambda j, o: "end" in s.mic, h.append)
    assert s.mic == [b"ab", "end"] and time.monotonic() - t0 > 0.9
    s = Session(after(h, lambda j: (j._queue_mic({"data": b"ab"}), j._on_ptt(False))))
    h.clear()
    t0 = time.monotonic()
    run(s, lambda j, o: "end" in s.mic, h.append)
    assert time.monotonic() - t0 < 0.9                   # key let go: at once


def answer(*extra):
    return [msg(data=VOICE), msg(server_content=content(output_transcription=st.NS(text="Sure."))), *extra,
            msg(server_content=content(turn_complete=True))]


def test_words_for_someone_else():
    h, ran = [], []
    overheard = lambda j: j._turn_ended("see you at six then", "on a call (teams)", time.monotonic())
    s = Session(after(h, overheard), st.call("lights"), *answer(), lambda: asyncio.sleep(0.2))
    j, _ = run(s, lambda j, o: s.read >= 4 and s.responses and not s.script, h.append,
               tools={"lights": lambda **k: ran.append(1) or "ok"}, stream=Speaker)
    assert not ran and "NOT DONE" in s.responses[0].response["result"]
    assert not Speaker.last.heard and "Sure" not in st.said(j)
    # The next thing is for him: heard and answered.
    h.clear()
    s = Session(after(h, overheard), *answer(),
                after(h, lambda j: j._turn_ended("Jarvis, what time is it?", "", time.monotonic())), *answer(),
                lambda: asyncio.sleep(0.3))
    run(s, lambda j, o: s.read >= 6 and Speaker.last.heard, h.append, stream=Speaker)
    assert bytes(Speaker.last.heard) == VOICE


def test_an_app_prompt_is_not_swallowed():
    h = []

    async def reminder():
        h[0]._turn_ended("see you at six then", "a different voice", time.monotonic())
        await h[0].session.send_client_content(turns={"parts": [{"text": "remind"}]}, turn_complete=True)
    s = Session(lambda: asyncio.sleep(0.05), reminder, *answer(), lambda: asyncio.sleep(0.3))
    run(s, lambda j, o: len(Speaker.last.heard) >= len(VOICE), h.append, stream=Speaker)
    assert bytes(Speaker.last.heard) == VOICE


def test_firmly_not():
    ctx = addressee.Context(now=1000.0)
    with mock.patch.object(addressee, "gather", lambda cfg=None: ctx), \
            mock.patch.object(addressee, "settings", lambda: {"mode": ctx.mode}):
        no = addressee.firmly_not
        assert not no("what's the weather") and not no("yeah I know")       # smart: a doubt is a yes
        ctx.in_call = True
        assert no("haha yeah exactly") and not no("Jarvis, mute the music")
        ctx.in_call, ctx.speaker = False, "other"
        assert no("open the window") and not no("Jarvis, open YouTube")
        ctx.speaker, ctx.mode = "unknown", "strict"
        assert no("what's the weather") and not no("Hey Jarvis, what's the weather")


def test_a_reply_waits_for_the_user():
    loc = Local(busy=True)
    s = Session(*answer(), lambda: asyncio.sleep(0.4), lambda: hush(loc))
    early = []

    def until(j, o):
        if loc.busy and s.read >= 3:
            early.append(bytes(Speaker.last.heard))
        return not loc.busy and len(Speaker.last.heard) >= len(VOICE)
    run(s, until, local=loc, stream=Speaker)
    assert early and not any(early)


async def hush(loc):
    loc.busy = False


def test_a_reply_the_user_talked_into_is_dropped():
    loc = Local(busy=True)
    s = Session(msg(data=VOICE), lambda: asyncio.sleep(0.3), msg(server_content=content(interrupted=True)),
                lambda: hush(loc), msg(data=b"\x05\x06" * 2400), msg(server_content=content(turn_complete=True)))
    run(s, lambda j, o: len(Speaker.last.heard) >= 4800, local=loc, stream=Speaker)
    assert bytes(Speaker.last.heard) == b"\x05\x06" * 2400


def test_a_radio_cannot_silence_him():
    s = Session(*answer())
    with mock.patch.object(main, "YIELD_LIMIT", 0.4):
        run(s, lambda j, o: len(Speaker.last.heard) >= len(VOICE), local=Local(busy=True), stream=Speaker)


def test_server_that_ignores_speech():
    h = []

    def ask(j):
        j._turn_ended("what is the time now", "", time.monotonic())
        j._unanswered_at = time.monotonic()
    s = Session(after(h, ask), lambda: asyncio.sleep(2.2), after(h, ask))
    _, opened = run(s, lambda j, o: len(o) == 2, h.append, more=[Session()], seconds=12)
    assert opened == [(MODEL_A, None), (MODEL_B, None)], opened
    h.clear()
    heard = msg(server_content=content(input_transcription=st.NS(text="what is the time now")))
    s = Session(after(h, ask), lambda: asyncio.sleep(2.2), heard, after(h, ask), lambda: asyncio.sleep(2.2))
    j, opened = run(s, lambda j, o: not s.script, h.append, seconds=12)
    assert len(opened) == 1                                 # not twice in a row


# ── talked over ──────────────────────────────────────────────────────────────

class VoicePrint:
    wants_audio = False

    def gate_barge(self, fire, reject=None):
        self.fire, self.reject = fire, reject
        return False


SPEECH = np.arange(1, 1 + 24000 * 2, dtype=np.int16).tobytes()       # 2 s, every sample different


def talk_over(decide):
    """2 s of answer; at 0.6 s somebody talks over it; `decide(j, voice print)` 0.5 s later."""
    vid, h, marks = VoicePrint(), [], {}

    def prep(j):
        h.append(j)
        j._voice_id = vid

    async def cut():
        await asyncio.sleep(0.6)
        j = h[0]
        j._voice_cut(b"wa", lambda pcm: j._queue_mic({"data": pcm}), "test")
        await asyncio.sleep(0.1)
        marks["at"] = len(Speaker.last.heard)
        for w in (b"it", b", make it Tuesday."):
            assert j._keep_saying(w)
        await asyncio.sleep(0.4)
        marks["held"] = len(Speaker.last.heard)
        decide(j, vid)
    s = Session(msg(data=SPEECH), cut, msg(server_content=content(turn_complete=True)))
    j, _ = run(s, lambda j, o: "held" in marks and not s.script and not j._is_speaking, prep, stream=Speaker)
    return s, j, marks, bytes(Speaker.last.heard)


def test_the_owner_stops_him_and_loses_no_word():
    s, _, marks, heard = talk_over(lambda j, v: v.fire())
    assert marks["at"] == marks["held"] < 0.75 * 48000, marks     # silent long before the verdict
    assert len(heard) == marks["held"]
    time.sleep(0.05)
    assert b"wait, make it Tuesday." in s.mic, s.mic


def test_someone_else_only_pauses_him():
    s, j, marks, heard = talk_over(lambda j, v: v.reject())
    assert marks["at"] == marks["held"]
    assert b"wait, make it Tuesday." not in s.mic
    # Picked up where he was: nothing skipped, at most a syllable said twice.
    assert heard.endswith(SPEECH[-4800:]) and len(SPEECH) <= len(heard) <= len(SPEECH) + 0.15 * 48000, \
        (len(heard), len(SPEECH))
    assert j._pause_again_at > time.monotonic()


def test_first_words_after_a_late_stop_are_played():
    j = main.JarvisLive.__new__(main.JarvisLive)
    j._spk_lock, j._flush_req, j._paused_until, j._reply_gen = threading.Lock(), False, 0.0, 0
    j._spk_stream = sp = Speaker()
    j._abort_playback()                     # stopped while nothing was being written
    j._write_out(sp, VOICE, 0)
    assert bytes(sp.heard) == VOICE and sp.active
    j._write_out(sp, VOICE, -1)             # left over from before an interruption
    assert bytes(sp.heard) == VOICE


def _main() -> int:
    failed = 0
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        try:
            fn()
            print(f"ok   {name}")
        except Exception as e:
            failed += 1
            print(f"FAIL {name}: {type(e).__name__}: {e}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    import os
    code = _main()
    sys.stdout.flush()
    os._exit(code)      # plugin and audio threads must not hold the exit
