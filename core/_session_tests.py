"""
Self-tests for the conversation loop in main.py, against a scripted Live server.

    python -m core._session_tests

The real JarvisLive.run() is used; only the socket, the sound card and the window
are stand-ins. No network, key, microphone or screen needed.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

try:
    import sounddevice  # noqa: F401
except Exception:                        # no PortAudio or no sound server (a CI runner)
    sys.modules["sounddevice"] = mock.MagicMock(
        PortAudioError=type("PortAudioError", (Exception,), {}))

import main
from core import apihealth, gemini, offline
from core.offline_brain import OfflineBrain
from core.plugin_loader import PluginRecord, PluginRegistry, discover_plugins
from google.genai import errors

QUOTA = "You exceeded your current quota, please check your plan"
MODEL_A, MODEL_B = gemini.LIVE_MODELS[:2]


def api_error(code, reason):
    try:
        errors.APIError.raise_error(code, reason, None)
    except errors.APIError as e:
        return e


def msg(**kw):
    base = dict(data=None, server_content=None, tool_call=None, go_away=None,
                session_resumption_update=None, tool_call_cancellation=None)
    return NS(**{**base, **kw})


def content(**kw):
    base = dict(output_transcription=None, input_transcription=None, interrupted=False,
                turn_complete=False)
    return NS(**{**base, **kw})


def call(name, cid="c1", **args):
    return msg(tool_call=NS(function_calls=[NS(id=cid, name=name, args=args)]))


class Session:
    """One scripted connection: items are messages, exceptions, or callables to await."""

    def __init__(self, *script):
        self.script, self.sent, self.responses = list(script), [], []
        self.read = 0

    async def receive(self):
        if not self.script:
            await asyncio.sleep(3600)
        while self.script:
            item = self.script.pop(0)
            if callable(item):
                await item()
                continue
            if isinstance(item, BaseException):
                raise item
            self.read += 1
            yield item

    async def send_client_content(self, **kw):
        self.sent.append(kw)

    async def send_realtime_input(self, **kw):
        pass

    async def send_tool_response(self, *, function_responses):
        self.responses += function_responses


class FakeStream:
    active, latency, device = True, 0.05, None

    def __init__(self, *a, **kw): ...
    def __enter__(self): return self
    def __exit__(self, *a): ...
    def start(self): ...
    def stop(self): ...
    def abort(self): ...
    def close(self): ...
    def write(self, data): ...


class NoDevice(FakeStream):
    def __init__(self, *a, **kw):
        raise main.sd.PortAudioError("Error querying device -1")


def drive(sessions, until, seconds=8.0, tools=None, stream=FakeStream, prepare=None,
          down=None):
    """Run the real loop over scripted sessions until `until(j, opened)` or time is up.
    `down` is [is the internet gone], which a script may change; None switches offline mode off.
    Returns (jarvis, [(model, resume handle) of each connect], finished)."""
    ui = mock.MagicMock()
    ui.muted, ui.current_file, ui._win._ready = False, None, True
    records = {n: PluginRecord(name=n, description=n, run=f, valid=True)
               for n, f in (tools or {}).items()}
    registry = PluginRegistry(records, lambda m: None)
    opened, finished = [], []
    patches = [
        mock.patch.object(main, "discover_plugins", lambda **kw: registry),
        mock.patch.object(main, "get_wake_word_enabled", lambda: False),
        mock.patch.object(main, "get_push_to_talk_enabled", lambda: False),
        mock.patch.object(main, "_gemini_usable", lambda: True),
        mock.patch.object(main.sd, "InputStream", stream),
        mock.patch.object(main.sd, "RawOutputStream", stream),
        mock.patch.object(main.audio_devices, "resolve", lambda *a: None),
        mock.patch.object(main.audio_devices, "prefetch", lambda: None),
        mock.patch("core.routines.desktop.attach", side_effect=RuntimeError("off in tests")),
        mock.patch("core.tasks.desktop.attach"),
        mock.patch("core.audio_watch.start"),
        mock.patch("core.keepawake.start"),
        mock.patch("core.voice_rules.make", lambda *a, **k: None),
        mock.patch("core.voicectl.quiet_active", lambda *a, **k: False),   # always day: at night the voice is halved
        mock.patch("core.handoff.publish"),
        mock.patch("core.handoff.latest_other", lambda *a, **k: None),
        mock.patch("core.transcript.append"),
        mock.patch("dashboard.server.DashboardServer", side_effect=RuntimeError("off in tests")),
        mock.patch.object(main.JarvisLive, "_save_session_summary", mock.AsyncMock()),
        mock.patch.object(offline, "check", lambda: bool(down and down[0])),
        mock.patch.object(offline, "confirm_down", lambda: bool(down and down[0])),
        mock.patch.object(offline, "enabled", lambda: down is not None),
        mock.patch.object(offline, "setup_is_local", lambda: False),
        mock.patch.object(offline, "make_plan", lambda log=None, reason="offline": offline.Plan(llm=OfflineBrain(), reason=reason)),
        mock.patch.object(offline, "WATCH_S", 0.1),
        mock.patch.object(offline, "RECHECK_S", 0.1),
    ]
    for p in patches:
        p.start()
    gemini._cooldown.clear()
    gemini._gone.clear()
    apihealth.reset()
    try:
        j = main.JarvisLive(ui)
        j._briefing_sent = True
        if prepare:
            prepare(j)
        queue = list(sessions)

        @asynccontextmanager
        async def open_session(model, config):
            opened.append((model, config.session_resumption.handle))
            if not queue:
                await asyncio.sleep(3600)
            nxt = queue.pop(0)
            if isinstance(nxt, BaseException):
                raise nxt
            yield nxt
        j._open_session = open_session

        async def go():
            task = asyncio.create_task(j.run())
            end = time.monotonic() + seconds
            while time.monotonic() < end and not task.done():
                if until(j, opened):
                    finished.append(True)
                    break
                await asyncio.sleep(0.02)
            # run() is built never to stop, so end it where a test may: a planned
            # reconnect, and then a SystemExit instead of the next connect.
            def leave():
                raise SystemExit
            j._ensure_executor = leave
            j._seen_ui, j.ui = j.ui, mock.MagicMock()      # what follows is not the test's
            j._is_speaking, j._reconnect_reason = False, "audio device"
            if j.session is not None:
                j._reconnect_event.set()
            else:
                task.cancel()
            await asyncio.sleep(5)
        loop = asyncio.new_event_loop()
        loop.set_exception_handler(lambda *a: None)     # the SystemExit above, reported twice
        with mock.patch("traceback.print_exc"):
            try:
                loop.run_until_complete(go())
            except SystemExit:
                pass
            for t in asyncio.all_tasks(loop):
                t.cancel()
            loop.run_until_complete(asyncio.sleep(0))
        return j, opened, bool(finished)
    finally:
        for p in reversed(patches):
            p.stop()


def said(j):
    log = (getattr(j, "_seen_ui", None) or j.ui).write_log.call_args_list
    return " | ".join(str(c.args[0]) for c in log)


# ── what went wrong is read out of the TaskGroup's wrapper ───────────────────

def test_quota_mid_session_moves_to_next_model():
    j, opened, ok = drive([Session(api_error(1011, QUOTA)), Session()],
                          lambda j, o: len(o) >= 2)
    assert ok and opened[0][0] == MODEL_A and opened[1][0] == MODEL_B, opened
    assert "out of quota" in said(j)


def test_bad_key_asks_for_a_key():
    j, _, ok = drive([Session(api_error(1007, "API key not valid. Please pass a valid API key."))],
                     lambda j, o: j.ui.prompt_reconfig.called)
    assert ok


def test_invalid_argument_is_not_a_bad_key():
    refused = api_error(1007, "Request contains an invalid argument.")
    try:
        j, opened, ok = drive([refused, refused, Session()], lambda j, o: len(o) >= 3 and j.session)
    finally:
        without, gemini._vocabulary_refused = gemini._vocabulary_refused, False
    assert ok and not j._seen_ui.prompt_reconfig.called
    assert without and opened[0][0] == opened[1][0], "first the same model without the list of names"


def test_retired_models_are_stepped_over():
    gone = api_error(1008, "models/x is not found for API version v1beta")
    j, opened, ok = drive([gone, Session()], lambda j, o: len(o) >= 2)
    assert ok and opened[1][0] == MODEL_B and "no longer available" in said(j), said(j)


def test_local_trouble_is_not_the_models_fault():
    e = PermissionError(13, "socket forbidden")
    assert not gemini.note_live_failure(MODEL_A, main._server_error_text(e))
    assert "OSError" in main._error_text(ExceptionGroup("x", [e]))


# ── reconnects ───────────────────────────────────────────────────────────────

def test_go_away_reconnects_with_the_conversation():
    handle = msg(session_resumption_update=NS(resumable=True, new_handle="H1"))
    first = Session(handle, msg(go_away=NS(time_left="50s")))
    j, opened, ok = drive([first, Session()], lambda j, o: len(o) >= 2,
                          prepare=lambda j: setattr(j, "_last_user_speech", 0.0))
    assert ok and opened[1][1] == "H1", opened
    assert said(j).count("online") == 1 and "Applying" not in said(j), said(j)


def test_a_turn_lost_with_the_connection_is_asked_again():
    """The line dies after taking a reminder and before answering it: once more, and only once."""
    async def ask():
        box[0].plugin_say("remind them about the stretch")
        while not first.sent:
            await asyncio.sleep(0.02)
        raise OSError("connection reset")

    async def drop():
        while not second.sent:
            await asyncio.sleep(0.02)
        raise OSError("connection reset")
    box = []
    first, second, third = Session(ask), Session(drop), Session()
    _, opened, ok = drive([first, second, third], lambda j, o: len(o) >= 3, prepare=box.append, seconds=30)
    assert ok, opened
    assert ["stretch" in str(x.sent) for x in (first, second, third)] == [True, True, False], (
        first.sent, second.sent, third.sent)


def test_an_announcement_is_no_answer():
    """The backup's "my usual voice isn't available" came out just after the reminder went in."""
    async def ask():
        box[0].plugin_say("remind them about the stretch")
        while not first.sent:
            await asyncio.sleep(0.02)

    async def drop():
        await asyncio.sleep(0.3)
        raise OSError("connection reset")
    said = msg(server_content=content(output_transcription=NS(text="I'm using a backup"), turn_complete=True))
    said.announced = True
    box = []
    first, second = Session(ask, said, drop), Session()
    _, opened, ok = drive([first, second], lambda j, o: "stretch" in str(second.sent), prepare=box.append, seconds=30)
    assert ok, (opened, first.sent, second.sent)


def test_a_quiet_note_survives_a_new_connection():
    """A resumed conversation knows what it knew at its last handle, not what came after."""
    async def told(s):
        while "the oven is on" not in text_of(s):
            await asyncio.sleep(0.02)

    async def note():
        await later(lambda: box[0]._resume_handle == "A")
        box[0].note_context("the oven is on")

    async def drop():
        raise OSError("connection reset")
    box = []
    first = Session(handle("A"), note, lambda: told(first), drop)
    second = Session(lambda: told(second), handle("B"), lambda: asyncio.sleep(0.1), drop)
    third = Session()

    def prepare(j):
        async def quiet(*a, **k):
            return True
        j._wait_quiet = quiet
        box.append(j)
    _, opened, ok = drive([first, second, third], lambda j, o: len(o) >= 3 and j.session is not None,
                          prepare=prepare, seconds=30)
    assert ok, opened
    assert [text_of(s).count("the oven is on") for s in (first, second, third)] == [1, 1, 0], opened


def test_the_newest_turns_stay_for_the_other_device():
    """Each turn is left there by its own thread, and the first may finish last."""
    import json
    import tempfile
    from pathlib import Path
    from core import handoff
    with tempfile.TemporaryDirectory() as d:
        now = time.time()
        kw = {"folder": Path(d), "name": "g14", "passphrase": ""}
        with mock.patch.object(handoff, "_must_seal", lambda: False):
            assert handoff.publish(["User: make it Osaka"], at=now, **kw)
            assert not handoff.publish(["User: where were we"], at=now - 1, **kw)
        assert "Osaka" in json.loads(next(Path(d).glob("*.json")).read_text(encoding="utf-8"))["turns"][0]


def test_the_same_answer_twice_is_shown_twice():
    """Asked again, or announced again, the same words are no echo of the last answer."""
    async def asked(n):
        while len(s.sent) < n:
            await asyncio.sleep(0.02)

    def answer(announced=False):
        m = msg(server_content=content(output_transcription=NS(text="Nothing on your calendar today"), turn_complete=True))
        m.announced = announced
        return m
    shown = []

    def prepare(j):
        log = j.ui.write_log
        j.ui.write_log = lambda t: (shown.append(t), log(t))

        async def go():
            while j.session is None:
                await asyncio.sleep(0.02)
            await j._answer_text("what do I have on")
            await later(lambda: len(said()) == 1)
            await j._answer_text("what do I have on")
        run = j.run

        async def both():
            t = asyncio.create_task(go())
            try:
                await run()
            finally:
                t.cancel()
        j.run = both

    def said():
        return [t for t in shown if "Nothing on your calendar" in t]
    s = Session(lambda: asked(1), answer(), lambda: asked(2), answer(), answer(), answer(True))
    drive([s], lambda j, o: len(said()) >= 3, prepare=prepare, seconds=20)
    assert len(said()) == 3, f"two answers and an announcement, but not the echo: {shown}"


def test_an_outage_and_back():
    """Online, the line drops, the offline engine takes over, the internet returns."""
    down, plans = [False], []

    async def cut():
        down[0] = True
        raise OSError("getaddrinfo failed")

    async def restore():
        plans.append(j_box[0]._offline_plan)
        j_box[0]._note_user("explain black holes")
        offline.remember_question("explain black holes")
        down[0] = False
        await asyncio.sleep(3600)
    j_box = []
    handle = msg(session_resumption_update=NS(resumable=True, new_handle="H1"))
    third = Session()
    j, opened, ok = drive([Session(handle, cut), Session(restore), third],
                          lambda j, o: len(o) >= 3 and third.sent, prepare=j_box.append, down=down)
    assert ok and plans[0] is not None, (opened, said(j))
    # Neither the offline engine nor the server afterwards gets the old handle.
    assert opened[1][1] is None and opened[2][1] is None, opened
    assert j._offline_plan is None and "No internet" in said(j) and "internet is back" in said(j), said(j)
    assert "black holes" in str(third.sent), third.sent


def test_out_of_quota_and_back():
    """Every voice model refuses the key: a stand-in takes over, and hands back when one answers."""
    plans, tries = [], []

    def answers():
        tries.append(1)
        gemini._cooldown.clear()
        return len(tries) > 1

    async def note():
        plans.append(j_box[0]._offline_plan)
        await asyncio.sleep(3600)

    def ready(j):
        j_box.append(j)
        j._last_user_speech = -1e9
    j_box = []
    quota = RuntimeError("1011 You exceeded your current quota")
    with mock.patch.object(offline, "QUOTA_WAITS_S", (0.1,)), mock.patch.object(gemini, "live_answers", answers):
        try:
            j, opened, ok = drive([quota] * len(gemini.LIVE_MODELS) + [Session(note), Session()],
                                  lambda j, o: len(o) >= len(gemini.LIVE_MODELS) + 2, prepare=ready, down=[False])
        finally:
            offline.note_quota(False)
    assert ok and plans[0] is not None and plans[0].reason == "quota", (opened, said(j))
    assert len(tries) == 2 and j._offline_plan is None, (tries, said(j))
    assert "out of reach" in said(j) and "voice is back" in said(j) and "No internet" not in said(j), said(j)


def test_repeated_setup_failures_wait_longer():
    waits, real = [], asyncio.sleep

    async def sleep(s, *a):
        if s in (3, 6, 12, 24, 48, 60):
            waits.append(s)
            s = 0
        await real(s, *a)

    def until(j, o):
        return len(waits) >= 7
    with mock.patch.object(main.asyncio, "sleep", sleep):
        _, _, ok = drive([api_error(1011, "Internal error encountered.") for _ in range(9)], until)
    assert ok and waits[:7] == [3, 6, 12, 24, 48, 60, 60], waits


# ── tools ────────────────────────────────────────────────────────────────────

def test_server_is_heard_while_a_tool_works():
    release = threading.Event()
    s = Session(call("slow"), msg(server_content=content(
        output_transcription=NS(text="still working on it"))), msg(server_content=content(
            turn_complete=True)))
    j, _, ok = drive([s], lambda j, o: "still working" in said(j),
                     tools={"slow": lambda parameters: release.wait(6) and "ok"})
    release.set()
    assert ok and not s.responses


def test_tool_result_goes_back():
    s = Session(call("quick"))
    _, _, ok = drive([s], lambda j, o: s.responses, tools={"quick": lambda parameters: "42"})
    assert ok and s.responses[0].response == {"result": "42"} and s.responses[0].id == "c1"


def test_a_changed_fact_is_saved_over_the_old_one():
    from memory import memory_manager as mm

    def slowly(*a):                         # the lookup that follows must still see it
        time.sleep(0.2)
        return mm.save_fact(*a)
    with tempfile.TemporaryDirectory() as d, mock.patch.object(mm, "MEMORY_PATH", Path(d) / "long_term.json"), \
            mock.patch.object(main, "save_fact", slowly):
        mm.update_memory({"identity": {"city": "Delft"}})
        s = Session(call("save_memory", category="identity", key="lives_in", value="Singapore"),
                    call("recall_memory", "c2", query="where do I live"))
        _, _, ok = drive([s], lambda j, o: len(s.responses) >= 2)
        answers = {r.id: r.response for r in s.responses}
        assert ok and answers["c1"] == {"result": "ok", "silent": True, "replaces": "Delft"}, answers
        assert "Singapore" in str(answers["c2"]) and list(mm.load_memory()["identity"]) == ["city"]


def test_a_guest_is_not_learnt_from():
    for guest, who in ((True, "Guest"), (False, "User")):
        s = Session(msg(server_content=content(input_transcription=NS(text="I live in Paris with my dog"))),
                    msg(server_content=content(turn_complete=True)))
        with mock.patch("core.guest_guard.guest_talking", lambda: guest), \
                mock.patch.object(main.JarvisLive, "_memory_hint", mock.AsyncMock()) as hint:
            j, _, ok = drive([s], lambda j, o: j._session_log)
        assert ok and j._session_log[0].startswith(who + ": I live"), j._session_log
        assert hint.called is not guest


class Heard(Session):
    """Also keeps the sound it was sent."""

    async def send_realtime_input(self, audio=None, **kw):
        if audio is not None:
            self.__dict__.setdefault("audio", []).append(bytes(audio.data))


def text_of(s):
    return " ".join(str(kw["turns"]) for kw in s.sent)


def handle(h):
    return msg(session_resumption_update=NS(resumable=True, new_handle=h))


def locked_phone(sessions, script, until, seconds=8.0):
    """Run with a linked phone. script(j, lock) is a coroutine; lock[0] is what the phone says."""
    from core import guest_guard as gg
    lock, prompts = [""], []

    def prepare(j):
        gg.locked_talk = lambda: j._bare
        build = j._build_config
        j._build_config = lambda: prompts.append(build()) or prompts[-1]
        j._session_log = ["User: the locker code is 4417"]
        j._log_last_at = time.time()

        async def go():
            while j.session is None:
                await asyncio.sleep(0.02)
            await script(j, lock)
        run = j.run

        async def both():
            t = asyncio.create_task(go())
            try:
                await run()
            finally:
                t.cancel()
        j.run = both
    with mock.patch.object(gg, "phone_lock", lambda: lock[0]), mock.patch.object(gg, "locked_talk", gg.locked_talk), \
            mock.patch.object(main, "format_memory_for_prompt", lambda m: "SISTER IS ASHA"), \
            mock.patch.object(main.JarvisLive, "_memory_hint", mock.AsyncMock()):
        gg.was_refused()
        j, opened, ok = drive(sessions, until, seconds, prepare=prepare)
    return j, opened, [str(p.system_instruction) for p in prompts], ok


async def later(ok, seconds=5.0):
    end = time.monotonic() + seconds
    while not ok() and time.monotonic() < end:
        await asyncio.sleep(0.02)
    assert ok()


def test_a_locked_phone_gets_a_talk_that_knows_nothing():
    from core import guest_guard as gg
    mine, bare, back = Heard(handle("MINE")), Heard(handle("BARE"), msg(server_content=content(
        input_transcription=NS(text="what is on my calendar"))), msg(server_content=content(turn_complete=True))), Heard()

    async def script(j, lock):
        await later(lambda: j._resume_handle == "MINE")
        j._forward_phone_audio(b"\1\0" * 160)
        await later(lambda: getattr(mine, "audio", None))
        lock[0] = "unlock"
        for n in range(2, 5):
            j._forward_phone_audio(bytes([n, 0]) * 160)
        await later(lambda: j._locked_said and j._bare)
        assert gg.check("calendar_control", {}) == gg.LOCKED_TEXT
        lock[0] = ""
    j, opened, prompts, ok = locked_phone([mine, bare, back], script, lambda j, o: "calendar" in text_of(back))
    assert ok, (opened, text_of(back))
    assert [h for _, h in opened] == [None, None, "MINE"], opened
    assert len(mine.audio) == 1 and [a[0] for a in bare.audio] == [2, 3, 4], "nothing lost, nothing overheard"
    assert "ASHA" in prompts[0] and "ASHA" not in prompts[1] and "4417" not in prompts[1]
    assert "[NAMES AND WORDS]" in prompts[0] and "[NAMES AND WORDS]" not in prompts[1]
    assert "[LOCKED PHONE]" in prompts[1] and "[LOCKED PHONE]" not in prompts[2] and "ASHA" in prompts[2]
    assert "unlocked" in text_of(back) and not bare.sent
    assert j._session_log[-1] == "Guest: what is on my calendar"


def test_typed_words_go_to_the_users_own_talk():
    mine, bare, back, again = Heard(handle("MINE")), Heard(), Heard(), Heard()

    async def script(j, lock):
        await later(lambda: j._resume_handle == "MINE")
        lock[0] = "unlock"
        j._forward_phone_audio(b"\2\0" * 160)
        await later(lambda: getattr(bare, "audio", None))
        await j.session.send_client_content(turns="quiet note", turn_complete=False)
        await j._answer_text("tell me about my sister")
        await later(lambda: "sister" in text_of(back))
        back.script.append(msg(server_content=content(turn_complete=True)))
        j._clear_stall()
        j._forward_phone_audio(b"\3\0" * 160)
    j, opened, prompts, ok = locked_phone([mine, bare, back, again], script, lambda j, o: getattr(again, "audio", None))
    assert ok, opened
    assert not bare.sent and "quiet note" in text_of(back)
    assert [h for _, h in opened] == [None, None, "MINE", None], opened
    assert not getattr(back, "audio", None), "the user's talk must not hear the locked phone"
    assert "ASHA" in prompts[2] and "ASHA" not in prompts[3]


def test_a_lost_question_waits_for_the_unlock():
    """The user's talk died before answering, and the next one is the locked phone's: not for that one."""
    async def drop():
        while "sister" not in text_of(mine):
            await asyncio.sleep(0.02)
        raise OSError("connection reset")
    mine, bare, back = Heard(handle("MINE"), drop), Heard(), Heard()

    async def script(j, lock):
        await later(lambda: j._resume_handle == "MINE")
        lock[0] = "unlock"
        j._want_bare = True
        await j._answer_text("tell me about my sister")
        await later(lambda: j._bare and j.session is not None, 15)
        await asyncio.sleep(0.3)
        assert not bare.sent, bare.sent
        lock[0] = ""
    _, opened, _, ok = locked_phone([mine, bare, back], script, lambda j, o: "sister" in text_of(back), 30)
    assert ok, (opened, text_of(back))
    assert not bare.sent


def test_a_phone_trigger_on_a_locked_phone_is_not_the_users_word():
    mine, bare, back = Heard(handle("MINE")), Heard(), Heard()
    seen = []

    async def script(j, lock):
        await later(lambda: j._resume_handle == "MINE")
        lock[0] = "unlock"
        j._forward_phone_audio(b"\2\0" * 160)
        await later(lambda: getattr(bare, "audio", None))
        j._last_user_speech = time.monotonic() - 60
        with mock.patch.object(main.injection_guard, "automatic", lambda: seen.append(j._bare)):
            await j._answer_text("tell me about my sister", auto=True)
            await later(lambda: "sister" in text_of(back))
    j, opened, _, ok = locked_phone([mine, bare, back], script, lambda j, o: len(seen) == 2)
    assert ok, (opened, seen)
    assert seen == [True, False] and not bare.sent, "said again when it is its turn: somebody spoke at the phone since"


def test_a_voice_over_a_personal_answer_stops_it():
    mine, bare = Heard(), Heard()
    loud, echo = b"\0\x20" * 1600, b"\x10\0" * 1600

    async def script(j, lock):
        lock[0] = "unlock"
        j._is_speaking = True
        for _ in range(30):
            j._forward_phone_audio(echo)
        assert not j._want_bare and j._is_speaking and len(j._locked_audio) <= 12
        for _ in range(4):
            j._forward_phone_audio(loud)
        assert not j._is_speaking and j._want_bare
    j, opened, _, ok = locked_phone([mine, bare], script, lambda j, o: getattr(bare, "audio", None))
    assert ok and loud in bare.audio and not getattr(mine, "audio", None)


def test_the_interpreter_hears_a_locked_phone():
    from core import interpreting
    mine, both, back, bare = Heard(handle("MINE")), Heard(handle("INTERP")), Heard(), Heard()

    async def script(j, lock):
        await later(lambda: j._resume_handle == "MINE")
        interpreting.start("English", "Tamil")
        await later(lambda: j._interp and j.session is not None)
        lock[0] = "unlock"
        j._forward_phone_audio(b"\1\0" * 160)
        await later(lambda: getattr(both, "audio", None))
        interpreting.stop()
        await later(lambda: not j._interp and j.session is not None)
        j._forward_phone_audio(b"\2\0" * 160)
    try:
        j, opened, _, ok = locked_phone([mine, both, back, bare], script, lambda j, o: getattr(bare, "audio", None), seconds=12.0)
    finally:
        interpreting.stop()
    assert ok and len(both.audio) == 1 and not getattr(back, "audio", None), opened
    assert [h for _, h in opened] == [None, None, "MINE", None], opened


def test_withdrawn_call_gets_no_answer():
    release, done = threading.Event(), threading.Event()

    async def pause():
        await asyncio.sleep(0.2)

    async def let_go():
        release.set()
    s = Session(call("slow"), pause, msg(tool_call_cancellation=NS(ids=["c1"])), let_go)

    def slow(parameters):
        release.wait(6)
        done.set()
        return "late"
    _, _, ok = drive([s], lambda j, o: done.is_set() and not j._tools_running,
                     tools={"slow": slow})
    assert ok and not s.responses, (ok, s.responses)


def test_failed_capture_does_not_blind_it():
    s = Session(call("screen_process", angle="camera", text="?"))
    with mock.patch.object(main, "_capture_camera", side_effect=RuntimeError("no camera")):
        j, _, ok = drive([s], lambda j, o: s.responses)
    assert ok and not j._vision_busy


def test_long_tool_is_not_a_dead_session():
    release = threading.Event()
    s = Session(call("slow"))

    def arm(j):
        j._rx_deadline = None

    def until(j, o):
        if j._tools_running and not getattr(j, "_armed", False):
            j._armed, j._rx_deadline = time.monotonic(), time.monotonic() - 1
        return getattr(j, "_armed", 0) and time.monotonic() - j._armed > 2.6
    j, opened, ok = drive([s, Session()], until, prepare=arm,
                          tools={"slow": lambda parameters: release.wait(6) and "ok"})
    release.set()
    assert ok and len(opened) == 1 and "stopped answering" not in said(j), said(j)


# ── a PC with no microphone or speakers ──────────────────────────────────────

def test_no_sound_devices_still_talks():
    s = Session(msg(data=b"\0" * 4800), msg(server_content=content(
        output_transcription=NS(text="hello there"), turn_complete=True)))
    j, opened, ok = drive([s, Session()], lambda j, o: "hello there" in said(j) and
                          "No microphone" in said(j) and "No speakers" in said(j), stream=NoDevice)
    assert ok and len(opened) == 1, (opened, said(j))


def test_interrupt_without_desk_mic_support():
    with mock.patch("core.deskmic.make", return_value=None):
        j, _, _ = drive([Session()], lambda j, o: j.session is not None)
        assert j._desk_mic() is None and j._desk_mic() is None
        j._barge_in_settings()
        assert j._barge_enabled
        j.interrupt()
        j._seen_ui = j.ui
    assert "Interrupted" in said(j)


def test_mic_queue_drops_the_oldest():
    j, _, _ = drive([Session()], lambda j, o: j.session is not None)
    j.out_queue = asyncio.Queue(maxsize=2)
    for i in range(4):
        j._queue_mic({"data": i})
    assert [j.out_queue.get_nowait()["data"] for _ in range(2)] == [2, 3]


# ── what each model generation is sent ───────────────────────────────────────

def test_setup_follows_the_model():
    decls = [{"name": "a"}, {"name": "b", "behavior": "NON_BLOCKING"}]
    new = gemini.live_tools("models/gemini-3.8-live", decls)
    assert [d["behavior"] for d in new] == ["BLOCKING", "NON_BLOCKING"] and "behavior" not in decls[0]
    assert gemini.live_tools("models/gemini-3.1-flash-live-preview", decls) is decls
    assert not gemini.live_takes("models/gemini-3.8-live", "proactivity")
    assert gemini.live_takes("models/gemini-3.1-flash-live-preview", "proactivity")


# ── plugins load once ────────────────────────────────────────────────────────

def test_plugins_load_once():
    with tempfile.TemporaryDirectory() as d:
        Path(d, "zz_once_test.py").write_text(
            "import sys\nsys._once = getattr(sys, '_once', 0) + 1\n"
            "PLUGIN = {'name': 'zz_once', 'description': 'x'}\ndef run(parameters): return 'ok'\n")
        Path(d, "zz_quits_test.py").write_text("raise SystemExit('needs tkinter')\n")
        with mock.patch("traceback.print_exc"):
            for _ in range(2):
                reg = discover_plugins(Path(d), set(), logger=lambda m: None)
        assert reg.has("zz_once") and sys._once == 1
        assert any("tkinter" in r.error for r in reg._all_records)
        sys.modules.pop("plugins.zz_once_test", None)


def test_how_far_the_words_are_ahead_of_the_voice():
    """The big screen holds its words and scenes back by this."""
    j = main.JarvisLive.__new__(main.JarvisLive)
    j.audio_in_queue = None
    assert j.speech_ahead() == 0.0
    j.audio_in_queue = asyncio.Queue()
    for _ in range(20):
        j.audio_in_queue.put_nowait(b"\0" * 2400)
    assert abs(j.speech_ahead() - 1.0) < 1e-6


def _main() -> int:
    failed = 0
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_")]
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception as e:
            failed += 1
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
    print(f"{len(tests) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    import os
    code = _main()
    sys.stdout.flush()
    os._exit(code)      # plugin and audio threads must not hold the exit
