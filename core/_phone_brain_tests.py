"""Self-tests for core/phone_brain.py:  python -m core._phone_brain_tests   (uses a throwaway memory file)"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

from core import phone_brain as pb
from memory import memory_manager as mm

_failed = 0


def check(name: str, ok: bool) -> None:
    global _failed
    _failed += not ok
    print(("PASS " if ok else "FAIL ") + name)


def main() -> int:
    said, handed = [], []
    with tempfile.TemporaryDirectory() as d, \
            mock.patch.object(mm, "MEMORY_PATH", Path(d) / "long_term.json"), \
            mock.patch("core.transcript.append", lambda who, text: said.append((who, text))), \
            mock.patch("core.handoff.publish", lambda turns, **k: handed.append((turns, k)) or True):
        mm.update_memory({"notes": {"bin_day": "Tuesday"}, "identity": {"name": "Sam"}})
        msg = {"type": "phone_memory", "last": 3, "changes": [
            {"id": 1, "op": "set", "cat": "relationships", "key": "sister", "value": "Asha"},
            {"id": 2, "op": "del", "cat": "notes", "key": "bin_day"},
            {"id": 3, "op": "set", "cat": "forgotten", "key": "x", "value": "not allowed"}, "junk"],
            "turns": [{"who": "user", "text": "hi"}, {"who": "jarvis", "text": "Evening."}, {"who": "user", "text": ""}]}
        for _ in range(2):                                    # a lost answer means it is sent again
            r = pb.exchange(msg)
        check("a fact from the phone is saved", r["memory"]["relationships"]["sister"]["value"] == "Asha")
        check("forgetting on the phone forgets here", "bin_day" not in r["memory"]["notes"])
        check("what was here stays", r["memory"]["identity"]["name"]["value"] == "Sam")
        check("bookkeeping is neither written nor sent", "forgotten" not in r["memory"] and "x" not in mm.load_memory().get("forgotten", {}))
        check("it says how far it heard", r["ack"] == 3 and r["turns"] == 3)
        check("the conversation is logged and handed over", said[:2] == [("You (on the phone)", "hi"), ("Jarvis (on the phone)", "Evening.")]
              and handed[0][1]["name"] == "phone")
        check("an empty or odd message changes nothing", pb.exchange({"changes": 5, "turns": "x", "last": "y"})["ack"] == 0)
        check("no key in the answer", "gemini_api_key" not in json.dumps(r))
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
