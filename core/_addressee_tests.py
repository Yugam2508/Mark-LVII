"""
Self-test for core/addressee.py and its pipeline hook.

    python -m core._addressee_tests

No network, no microphone: each signal is driven with a fake Context.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import addressee as A  # noqa: E402

_ok = _fail = 0
_failures: list[str] = []


def check(name, cond, detail=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        _failures.append(name)
        print(f"  FAIL  {name}   {detail}")


def ctx(**k):
    return A.Context(now=1000.0, **k)


def test_name():
    check("'Jarvis, what time is it' is addressed", A.decide("Jarvis, what time is it", ctx()).named)
    check("trailing name is a vocative", A.decide("what time is it Jarvis", ctx()).named)
    check("hey jarvis", A.decide("hey jarvis play something", ctx(speaker="other")).addressed)
    d = A.decide("Jarvis is so slow today", ctx())
    check("third-person mention is not a call", not d.named, d.reason)
    d = A.decide("I told Jarvis to do that yesterday and it just sat there", ctx())
    check("'told Jarvis' is about it", not d.named, d.reason)
    check("misheard name still works", A.decide("Jarvas, open notepad", ctx()).named)


def test_wake_and_window():
    check("wake word makes anything addressed",
          A.decide("yeah okay haha", ctx(last_wake=990.0)).addressed)
    check("wake expires", not A.decide("mom, dinner?", ctx(last_wake=900.0, mode="smart")).addressed)
    d = A.decide("yeah", ctx(last_jarvis_spoke=995.0, jarvis_asked=True))
    check("'yeah' right after JARVIS asked is addressed", d.addressed, d.reason)
    d = A.decide("yeah", ctx(last_jarvis_spoke=500.0))
    check("'yeah' out of the window is a reaction", not d.addressed, d.reason)
    d = A.decide("yes", ctx(last_jarvis_spoke=960.0, jarvis_asked=True))
    check("question window is longer than plain window", d.addressed, d.reason)
    d = A.decide("name carries", ctx(last_named=995.0))
    check("name a moment ago carries to follow-up", d.addressed)


def test_speaker_private_call():
    d = A.decide("open spotify", ctx(speaker="other"))
    check("another voice is not addressed", not d.addressed, d.reason)
    check("...unless it names JARVIS", A.decide("Jarvis open spotify", ctx(speaker="other")).addressed)
    check("owner voice nudges up", A.decide("hmm", ctx(speaker="owner")).score
          > A.decide("hmm", ctx(speaker="unknown")).score)
    d = A.decide("open spotify", ctx(private=True))
    check("private mode drops un-named speech", not d.addressed, d.reason)
    check("private mode still hears its name", A.decide("Jarvis, I'm back", ctx(private=True)).addressed)
    check("private mode lets the answer to its own question through",
          A.decide("yes", ctx(private=True, last_jarvis_spoke=995.0, jarvis_asked=True)).addressed)
    d = A.decide("I think we should move the sofa over there", ctx(in_call=True, call_app="teams"))
    check("statement on a call is dropped", not d.addressed, d.reason)
    d = A.decide("open the calendar", ctx(in_call=True, call_app="teams"))
    check("clear command on a call is still answered (conservative)", d.addressed, d.reason)
    check("named on a call is answered",
          A.decide("Jarvis open the calendar", ctx(in_call=True)).addressed)


def test_content():
    for t in ("what's the weather tomorrow", "set a timer for ten minutes", "play some jazz",
              "remind me to call the dentist"):
        check(f"command: {t}", A.decide(t, ctx()).addressed)
    for t in ("haha yeah", "mom, can you come here", "Mike, did you see that",
              "are you coming to dinner tonight"):
        d = A.decide(t, ctx())
        check(f"for others: {t}", not d.addressed, f"{d.score} {d.reason}")
    d = A.decide("so then he said it was fine", ctx())
    check("ambiguous narration flagged for a second opinion or dropped", d.ambiguous or not d.addressed,
          f"{d.score}")
    check("unknown text is answered by default", A.decide("blue fish seven", ctx()).addressed)


def test_modes():
    check("off answers everything", A.decide("mom, dinner", ctx(mode="off", speaker="other")).addressed)
    check("strict ignores un-named commands", not A.decide("open spotify", ctx(mode="strict")).addressed)
    check("strict answers named", A.decide("Jarvis open spotify", ctx(mode="strict")).addressed)
    check("strict keeps window", A.decide("yes", ctx(mode="strict", last_jarvis_spoke=995.0)).addressed)


def test_live_state():
    A.set_speaker_provider(lambda: "other")
    c = A.gather({"mode": "smart", "window_s": 20.0, "wake_s": 30.0, "calls": False,
                  "ask_model": True, "gate_mic": "private"})
    check("gather reads the speaker provider", c.speaker == "other")
    A.set_speaker_provider(None)
    A.note_wake()
    check("note_wake is seen by gather", A.decide("hmm", A.gather({"mode": "smart", "window_s": 20.0, "wake_s": 30.0,
                                                                    "calls": False})).addressed)
    A.note_speaking(True)
    A.note_said("Shall I send it?")
    A.note_speaking(False)
    c = A.gather({"mode": "smart", "window_s": 20.0, "wake_s": 30.0, "calls": False})
    check("window opens when JARVIS stops, asked flag kept", c.jarvis_asked and c.now - c.last_jarvis_spoke < 1)
    # gate needs private/ calls; with a fresh wake it must stay open
    check("recent wake never gates the mic", A.should_gate_mic({"mode": "smart", "gate_mic": "calls",
                                                                 "wake_s": 30.0, "window_s": 20.0, "calls": False})[0] is False)


def test_pipeline_hook():
    from providers.engine_pipeline import PipelineEngine

    class Eng(PipelineEngine):
        def __init__(self):
            self.logs = []
            self._log = self.logs.append

    e = Eng()
    orig = A.judge
    try:
        A.judge = lambda t, speaker=None: A.Decision(False, 0.1, "test")
        check("hook drops a not-addressed turn", asyncio.run(e._for_someone_else("blah")) is True)
        A.judge = lambda t, speaker=None: A.Decision(True, 0.9, "test")
        check("hook keeps an addressed turn", asyncio.run(e._for_someone_else("blah")) is False)
        A.judge = lambda t, speaker=None: (_ for _ in ()).throw(RuntimeError("boom"))
        check("hook errors answer the turn", asyncio.run(e._for_someone_else("blah")) is False)
        A.judge = lambda t, speaker=None: A.Decision(True, 0.45, "meh", ambiguous=True)
        orig_ask = A.ask_model
        A.ask_model = lambda *a, **k: False
        check("ambiguous + model says no -> dropped", asyncio.run(e._for_someone_else("x")) is True)
        A.ask_model = lambda *a, **k: None
        check("ambiguous + model silent -> answered", asyncio.run(e._for_someone_else("x")) is False)
        A.ask_model = orig_ask
    finally:
        A.judge = orig


def test_plugin():
    import importlib
    p = importlib.import_module("plugins.stay_silent")
    check("stay_silent returns a silence marker", p.run({"action": "silent"}).startswith("[SILENT]"))
    check("bad mode is refused politely", "Say which mode" in p.run({"action": "mode", "mode": "x"}))


def main() -> int:
    for t in (test_name, test_wake_and_window, test_speaker_private_call, test_content,
              test_modes, test_live_state, test_pipeline_hook, test_plugin):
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
