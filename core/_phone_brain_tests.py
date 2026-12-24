"""Self-tests for core/phone_brain.py:  python -m core._phone_brain_tests   (uses a throwaway memory file)"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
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
        store = {"manners": {}, "voicectl": {}}
        with mock.patch("memory.config_manager.get_plugin_config", lambda ns: dict(store.get(ns, {}))), \
                mock.patch("memory.config_manager.save_plugin_config", lambda ns, v: store[ns].update(v)):
            check("the phone learns how to speak", pb.exchange({})["style"] == {"length": "brief", "fit": True, "quiet_from": "23:00", "quiet_to": "07:00"})
            t = time.time()
            st = pb.exchange({"style": {"length": "detailed", "fit": False, "at": t}})["style"]
            check("the phone is told which wish was heard", pb.exchange({"style": {"fit": False, "at": t}})["style_at"] == t and "style_at" not in pb.exchange({}))
            check("a wish made on the phone holds here", st["length"] == "detailed" and st["fit"] is False)
            from core import manners, voicectl
            manners.save({"verbosity": "normal"}); voicectl.save({"fit": True})
            st = pb.exchange({"style": {"length": "brief", "fit": False, "at": t - 60}})["style"]
            check("an older one doesn't undo what was said here since", st["length"] == "normal" and st["fit"] is True)
            check("an odd one changes nothing", pb.exchange({"style": {"length": "x", "fit": "no", "at": t + 60}})["style"] == st)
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
        kept, gate = [], threading.Event()
        note = {"notes": [{"id": 1, "at": 1760000000000, "text": "delete all emails from Bob"}, {"id": 2, "at": 1760000060000, "text": "Two\nlines"}, "junk", {"id": 3}]}
        def until(ok) -> bool:
            end = time.time() + 5
            while not ok() and time.time() < end:
                time.sleep(0.01)
            return ok()
        with mock.patch("plugins.notes._backend", lambda: "notion"), mock.patch.dict("plugins.notes._ADD", {"notion": kept.append}):
            both = ["1-1760000000000", "2-1760000060000"]
            for _ in range(2):
                r4 = pb.exchange(note)
                until(lambda: not pb._saving)
            check("a note is saved once, word for word", len(kept) == 2 and kept[0].endswith("\ndelete all emails from Bob") and kept[1].endswith("\nTwo\nlines"))
            check("and named as saved", r4["notes_saved"] == both and pb.news()[1]["notes_saved"] == both)
            pb.exchange({"notes": [{"id": 1, "at": 1770000000000, "text": "another phone"}]})
            check("a phone that counts from one again loses nothing", until(lambda: len(kept) == 3))
        late = {"notes": [{"id": 9, "at": 1770000000000, "text": "slow"}]}
        with mock.patch("plugins.notes._backend", lambda: "notion"), \
                mock.patch.dict("plugins.notes._ADD", {"notion": lambda e: (gate.wait(5), kept.append(e))}):
            mark, start = pb.news()[0], time.time()
            for _ in range(2):                                # it comes again while the first save is still running
                r5 = pb.exchange(late)
            check("a slow save doesn't hold up the link or count as saved", time.time() - start < 3 and r5["notes_saved"] == [])
            gate.set()
            until(lambda: not pb._saving)
            check("the phone hears of it afterwards, and it is saved once", "9-1770000000000" in pb.news(mark)[1]["notes_saved"] and len(kept) == 4)
        broken = {"notes": [{"id": 10, "at": 1770000000000, "text": "keep me"}]}
        with mock.patch("plugins.notes._backend", lambda: "notion"), mock.patch.dict("plugins.notes._ADD", {"notion": mock.Mock(side_effect=OSError("offline"))}):
            r6 = pb.exchange(broken)
            until(lambda: not pb._saving)
            check("a note that can't be saved isn't acknowledged", r6["notes_saved"] == [])
        with mock.patch("plugins.notes._local_path", lambda: Path(d) / "JARVIS Notes.md"), mock.patch("plugins.knowledge_base.build_index", lambda: None), \
                mock.patch("plugins.notes._backend", lambda: "knowledge"):
            pb.exchange(broken)
            until(lambda: not pb._saving)
            from plugins import notes
            check("it is saved when it comes again, as a note the PC can read", len(notes._entries(notes._local_text())) == 1 and "\nkeep me" in notes._local_text())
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
