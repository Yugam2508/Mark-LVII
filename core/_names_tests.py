"""Self-tests for core/names.py and providers/voice_match.py:  python -m core._names_tests   (a throwaway memory file)"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import gemini, names, phone_brain, voice_rules  # noqa: E402,F401
from memory import checkup, memory_manager as mm  # noqa: E402
from providers import engine_pipeline, stt_quality, voice_match  # noqa: E402

CASES = json.loads((Path(__file__).parent / "names_cases.json").read_text(encoding="utf-8"))
_ok = _fail = 0


def check(name, cond, detail=""):
    global _ok, _fail
    if cond:
        _ok += 1
    else:
        _fail += 1
        print(f"  FAIL {name} {detail}")


def fresh():
    mm.MEMORY_PATH = Path(tempfile.mkdtemp()) / "long_term.json"


def test_the_line_both_devices_keep():
    for t in CASES["taught"]:
        check(f"{t['word']} is written the shared way", names.write(t) == t["line"], names.write(t))
        check(f"{t['word']} is read back", names.read(t["line"]) == {k: t[k] for k in ("word", "say", "heard")}, names.read(t["line"]))
        check(f"{t['word']} has the shared key", names.key_of(t["word"]) == t["key"], names.key_of(t["word"]))


def test_what_was_heard():
    for said, want in CASES["fix"]:
        got = names.fix(said, CASES["taught"])
        check(f"heard: {said}", got == want, got)


def test_taught_once():
    fresh()
    check("nothing taught changes nothing", names.fix("call shovel") == "call shovel" and names.lexicon() == {})
    names.learn("Siobhan", "shiv-awn")
    names.learn("siobhan", "", ["shovel", "me"])
    w = names.words()
    check("one entry, both facts", len(w) == 1 and w[0]["say"] == "shiv-awn" and w[0]["heard"] == ["shovel"], w)
    names.learn("Ann", "an")
    names.learn("Anne", "an")
    names.learn("Anne Marie", "an ma-ree")
    check("names that look alike stay apart", len(names.words()) == 4, names.words())
    check("a small word is no name", names.learn("me", "mee") is None and names.learn("", "x") is None)
    check("the backup voices say it", "shiv-awn" in engine_pipeline._normalise_for_voice("Siobhan is here for you and the time is right."),
          engine_pipeline._normalise_for_voice("Siobhan is here for you and the time is right."))
    check("the recognisers know it", "Siobhan" in stt_quality.user_vocabulary() and "Siobhan" in names.vocabulary())
    check("the live voice is told", 'Siobhan: say "shiv-awn"' in names.prompt_block(), names.prompt_block())
    check("it isn't told twice", "shiv-awn" not in mm.format_memory_for_prompt(mm.load_memory()))
    check("the phone gets it", "word_siobhan" in phone_brain._known()["memory"]["notes"])
    mm.update_memory({"notes": {"word_ann": {"value": "Ann: say \"an\"", "source": "user", "updated": "2020-01-01"}}})
    check("it doesn't go stale", not [r for r in checkup.stale() if r[1].startswith("word_")])


def test_from_the_phone():
    fresh()
    phone_brain.exchange({"changes": [{"id": 1, "op": "set", "cat": "notes", "key": "word_siobhan", "at": 1,
                                       "value": CASES["taught"][0]["line"], "updated": "2026-12-23"}], "last": 1})
    check("what the phone was taught is known here", names.fix("call shovel") == "call Siobhan", names.words())


def test_voice_model():
    new, old = "models/gemini-3.8-live", "models/gemini-3.1-flash-live-preview"
    check("only 3.8 takes names", gemini.live_takes(new, "custom_vocabulary") and not gemini.live_takes(old, "custom_vocabulary"))
    gemini.refuse_vocabulary()
    check("a refusal is remembered", not gemini.live_takes(new, "custom_vocabulary"))
    gemini._vocabulary_refused = False


def test_the_backup_sounds_alike():
    from memory import config_manager as cm
    was, have = cm.get_voice, ["de_DE-thorsten-medium", "en_GB-alan-medium", "en_GB-jenny_dioco-medium", "en_US-amy-low"]
    try:
        cm.get_voice = lambda: "Charon"
        check("a man for a man", voice_match.pick("piper", have) == "en_GB-alan-medium" and voice_match.pick("kokoro") == "bm_george"
              and voice_match.pick("edge") == "en-GB-RyanNeural")
        cm.get_voice = lambda: "Kore"
        check("a woman for a woman", voice_match.pick("piper", have) == "en_GB-jenny_dioco-medium" and voice_match.pick("kokoro") == "bf_emma")
        check("whatever is there, before silence", voice_match.pick("piper", have[:1]) == have[0])
    finally:
        cm.get_voice = was


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print(f"{_ok} passed, {_fail} failed")
    sys.exit(1 if _fail else 0)
