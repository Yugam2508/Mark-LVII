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
            mock.patch("plugins._life_store.folder", lambda: Path(d)), \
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
        shop = {"list_last": 2, "list_changes": [
            {"id": 1, "op": "add", "list": "groceries", "items": ["2 litres milk", "eggs"]},
            {"id": 2, "op": "add", "list": "hardware", "items": ["screws"]}, "junk", {"op": "add", "items": "x"}]}
        for _ in range(2):
            r2 = pb.exchange(shop)
        check("shopping from the phone is added once", r2["lists"] == {"groceries": ["2 l milk", "eggs"], "hardware": ["screws"]} and r2["list_ack"] == 2)
        r3 = pb.exchange({"list_last": 3, "list_changes": [{"id": 3, "op": "off", "list": "groceries", "items": ["2 l milk"]}]})
        check("bought on the phone is ticked here", r3["lists"]["groceries"] == ["eggs"])
        with mock.patch("plugins.shopping_list.from_phone", side_effect=OSError("locked")):
            check("a list that can't be saved isn't acknowledged", "list_ack" not in pb.exchange(shop))
        from types import SimpleNamespace as NS
        rows = [{"source": "reminder", "enabled": True, "text": "Call mum", "next_ts": 2000.0},
                {"source": "reminder", "enabled": True, "text": "past", "next_ts": 900.0},
                {"source": "", "enabled": True, "text": "a routine", "next_ts": 2000.0}]
        with mock.patch("core.routines.desktop.engine", lambda: NS(list=lambda: rows)):
            check("only coming reminders go to the phone", pb._reminders(now=1000.0) == [{"what": "Call mum", "at": 2000}])
        mark, first = pb.news()
        check("a linked phone is told once", first["ack"] == 0 and pb.news(mark) == (mark, None))
        mm.update_memory({"notes": {"wifi": "upstairs"}})
        check("and again when something changes", pb.news(mark)[1]["memory"]["notes"]["wifi"]["value"] == "upstairs")
        box = {}
        with mock.patch("memory.config_manager.get_plugin_config", lambda ns: dict(box.get(ns, {}))), \
                mock.patch("memory.config_manager.save_plugin_config", lambda ns, v: box.setdefault(ns, {}).update(v)):
            told = {"0123456789ab@1140": "offered"}
            r4 = pb.exchange({"noticed": {**told, "AC on at 23:00": "offered"}})
            check("what the phone offered isn't offered here", r4["noticed"] == told and pb.exchange({"noticed": 5})["noticed"] == told)
        check("no key in the answer", "gemini_api_key" not in json.dumps(r))
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
