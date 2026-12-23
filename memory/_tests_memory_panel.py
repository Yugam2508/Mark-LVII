"""Offline tests for looking through, correcting and forgetting facts: memory/browse.py and the MEMORY
panel over it (drawn offscreen). Everything goes to a temp folder.

    python -m memory._tests_memory_panel
"""
import datetime as dt
import os
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import transcript  # noqa: E402
from memory import browse, episodes, memory_manager as mm, recall, semantic  # noqa: E402
from plugins import device_sync, long_term_memory  # noqa: E402

TMP = pathlib.Path(tempfile.mkdtemp())
mm.MEMORY_PATH = TMP / "long_term.json"
mm.BASE_DIR = TMP
transcript.DIR = TMP / "conversations"
transcript.enabled = lambda: True
semantic.engine = lambda: semantic._BUILTIN
semantic.warm = lambda: None
TODAY = dt.date.today()


def ago(days):
    return (TODAY - dt.timedelta(days=days)).isoformat()


def start():
    for p in TMP.glob("long_term*"):
        p.unlink()
    transcript.DIR.mkdir(exist_ok=True)
    for p in transcript.DIR.glob("*"):
        p.unlink()
    transcript._file(TODAY - dt.timedelta(days=9)).write_text(
        "10:00  You: we just moved to Singapore\n10:01  Jarvis: Singapore is lovely.\n10:02  You: the bins go out on Friday\n",
        encoding="utf-8")
    transcript._file(TODAY - dt.timedelta(days=2)).write_text("09:00  Guest: I love Singapore\n09:01  You: Singapore is hot\n",
                                                              encoding="utf-8")
    mm.save_memory({**mm._empty_memory(),
                    "identity": {"city": {"value": "Singapore", "updated": ago(9), "source": "auto",
                                          "was": [{"value": "Delft", "until": ago(9)}, {"value": "Chennai", "until": ago(900)}]}},
                    "relationships": {"ayse_likes": {"value": "<b>pottery</b> & tea", "updated": ago(1), "source": "phone"}},
                    "notes": {"bin_day": "Friday"},
                    "relations": {"r_1": {"value": "Ayse | works at | ASML", "updated": ago(3)}},
                    "followups": {"f": {"value": "hidden", "updated": ago(0)}}})


def test_rows_and_search():
    start()
    rows = browse.rows()
    assert [r["key"] for r in rows] == ["ayse_likes", "r_1", "city", "bin_day"]
    assert rows[0]["source"] == "told to the phone" and rows[2]["source"] == "picked up from a conversation"
    assert rows[1]["value"] == "Ayse works at ASML" and not rows[1]["editable"]
    assert [r["key"] for r in browse.rows("delf")] == ["city"]            # an older value counts
    assert [r["key"] for r in browse.rows("ayse pott")] == ["ayse_likes"]
    assert browse.rows("ayse nothing") == [] and browse.rows("hidden") == []


def test_where_it_came_from():
    start()
    got = browse.origin("identity", "city")
    assert got == {"said": f"{ago(9)} 10:00  You: we just moved to Singapore", "lines": 4}
    assert browse.origin("relations", "r_1") == {"said": "", "lines": 0}


def test_correcting():
    start()
    assert browse.correct("identity", "city", "Eindhoven")
    e = mm.load_memory()["identity"]["city"]
    assert e["value"] == "Eindhoven" and e["was"][0]["value"] == "Singapore" and e["source"] == "user"
    assert browse.correct("identity", "city", "Utrecht", was_wrong=True)
    m = mm.load_memory()
    assert "Eindhoven" not in [w["value"] for w in m["identity"]["city"]["was"]]
    assert recall.is_forgotten(m, "city", "Eindhoven") and not recall.is_forgotten(m, "city", "Utrecht")
    assert not browse.correct("identity", "city", "  ") and not browse.correct("identity", "city", "Utrecht")
    assert not browse.correct("identity", "gone", "x") and not browse.correct("relations", "r_1", "x")


def test_forgetting_one_fact():
    start()
    episodes.backfill()
    assert browse.forget("identity", "city")
    m = mm.load_memory()
    assert not m["identity"] and m["notes"] and m["episodes"]
    assert all(recall.is_forgotten(m, "city", v) for v in ("Singapore", "Delft"))
    assert not recall.is_forgotten(m, "trip", "flew to Singapore")        # only this fact was asked for
    assert "Singapore" in "".join(p.read_text(encoding="utf-8") for p in transcript.DIR.glob("*.md"))
    before = time.time() - 60      # a device that was out of reach sends what it heard before the forget
    mm.update_memory({"identity": {"city": {"value": "Singapore", "at": before}}})
    assert not mm.load_memory()["identity"]
    assert not browse.forget("identity", "city")


def test_forgetting_it_everywhere():
    start()
    episodes.backfill()
    assert browse.forget("identity", "city", conversations=True)
    left = "".join(p.read_text(encoding="utf-8") for p in [*transcript.DIR.glob("*.md"), *TMP.glob("long_term*")])
    assert "Singapore" not in left and "bins go out" in left
    assert recall.is_forgotten(mm.load_memory(), "trip", "flew to Singapore")


def test_forgetting_an_older_value():
    start()
    browse.forget_earlier("identity", "city", "Delft")
    e = mm.load_memory()["identity"]["city"]
    assert e["value"] == "Singapore" and [w["value"] for w in e["was"]] == ["Chennai"]


def test_the_other_computer_follows():
    start()
    base = mm.load_memory()
    browse.forget("notes", "bin_day")
    browse.correct("identity", "city", "Eindhoven", was_wrong=True)
    ours = mm.load_memory()
    other = device_sync.merge(base, base, ours)[0]                        # it had changed nothing
    assert "bin_day" not in other["notes"] and other["identity"]["city"]["value"] == "Eindhoven"
    assert other["forgotten"] == ours["forgotten"]


def test_the_phones_memory_page():
    """What is corrected or forgotten in the phone app arrives through core/phone_brain.py, maybe days late."""
    from core import phone_brain
    now = int(time.time())

    def send(*changes):
        for _ in range(2):                                                # the answer got lost: it comes again
            phone_brain._apply([{"id": 1, "updated": TODAY.isoformat(), "at": now - 30, **c} for c in changes])
        return mm.load_memory()

    start()
    m = send({"op": "set", "cat": "identity", "key": "city", "value": "Utrecht"})                   # it changed
    assert m["identity"]["city"]["value"] == "Utrecht" and m["identity"]["city"]["was"][0]["value"] == "Singapore"
    m = send({"op": "set", "cat": "identity", "key": "city", "value": "Leiden", "old": "Utrecht", "at": now - 20})   # it was wrong
    assert m["identity"]["city"]["value"] == "Leiden"
    assert "Utrecht" not in [w["value"] for w in m["identity"]["city"]["was"]] and recall.is_forgotten(m, "city", "Utrecht")
    m = send({"op": "del_was", "cat": "identity", "key": "city", "old": "Delft"})
    assert [w["value"] for w in m["identity"]["city"]["was"]] == ["Singapore", "Chennai"]
    m = send({"op": "del", "cat": "identity", "key": "city", "old": "Leiden", "at": now - 10})
    assert not m["identity"] and all(recall.is_forgotten(m, "city", v) for v in ("Leiden", "Singapore"))
    assert m["notes"] and "Singapore is hot" in "".join(p.read_text(encoding="utf-8") for p in transcript.DIR.glob("*.md"))

    start()                                                               # with the conversation lines about it
    send({"op": "del", "cat": "identity", "key": "city", "old": "Singapore", "lines": True})
    assert "Singapore" not in "".join(p.read_text(encoding="utf-8") for p in transcript.DIR.glob("*.md"))

    start()                                                               # this PC heard something newer meanwhile
    mm.update_memory({"identity": {"city": {"value": "Tokyo", "source": "user"}}})
    m = send({"op": "del", "cat": "identity", "key": "city", "old": "Singapore", "at": now - 3600})
    assert m["identity"]["city"]["value"] == "Tokyo" and "Singapore" not in [w["value"] for w in m["identity"]["city"]["was"]]
    assert send({"op": "del", "cat": "identity", "key": "city", "old": "Tokyo", "at": now - 3600})["identity"]["city"]["value"] == "Tokyo"
    assert send({"op": "burn", "cat": "notes", "key": "bin_day", "value": "x"})["notes"]["bin_day"] == "Friday"
    assert not send({"op": "del", "cat": "notes", "key": "bin_day"})["notes"]                        # an app from before the page


def test_voice_opens_the_panel():
    start()

    class Player:
        opened = None

        def show_memory(self, q):
            self.opened = q
    p = Player()
    long_term_memory.run({"action": "show", "query": "ayse pott"}, p)
    assert p.opened == "ayse pott"
    assert "only on the PC" in long_term_memory.run({"action": "show"}, None)


def test_the_panel():
    try:
        from PyQt6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QWidget
    except ImportError:
        print("     (no PyQt6 here, panel not drawn)")
        return
    app = QApplication.instance() or QApplication([])
    from gui.overlays import MemoryOverlay
    start()
    home = QWidget()
    home.resize(900, 760)
    home.show()
    ov = MemoryOverlay(home)
    ov.show()

    def turn(until=lambda: True, seconds=5.0):
        end = time.time() + seconds
        for _ in range(5):
            app.processEvents()
        while not until() and time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        assert until()
        app.processEvents()

    def texts():
        return [w.text() for w in ov._scroll.widget().findChildren(QLabel)]

    def press(name):
        next(b for b in ov._scroll.widget().findChildren(QPushButton) if name in (b.text(), b.accessibleName())).click()
        turn()
    turn()
    assert "<b>pottery</b> & tea" in texts()                               # shown as written, not as markup
    ov._search.setText("delft")
    turn(lambda: "1 matching" == ov._count.text())
    press("Open city")
    turn(lambda: any("we just moved" in t for t in texts()))
    assert any(t.startswith("Before: Delft") for t in texts())
    press("CORRECT")
    ov._scroll.widget().findChild(QLineEdit).setText("Eindhoven")
    press("IT CHANGED")
    assert mm.load_memory()["identity"]["city"]["value"] == "Eindhoven"
    ov.show_search("bin")
    turn()
    press("Open bin day")
    turn(lambda: ov._origin is not None)
    press("FORGET")
    assert mm.load_memory()["notes"]                                       # asks first
    press("CANCEL")
    press("FORGET")
    press("ALSO 1 CONVERSATION LINE")
    assert not mm.load_memory()["notes"] and "Nothing about that." in texts()


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
                print("PASS", name)
            except Exception as e:
                import traceback
                failed += 1
                print("FAIL", name, repr(e))
                traceback.print_exc()
    sys.stdout.flush()
    os._exit(1 if failed else 0)
