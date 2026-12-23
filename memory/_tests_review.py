"""Offline tests for the weekly tidy-up: memory/review.py, its voice side and its place in the MEMORY panel.

    python -m memory._tests_review
"""
import datetime as dt
import os
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import addons, gemini, injection_guard, transcript  # noqa: E402
from memory import checkup, extract, memory_manager as mm, recall, review, semantic  # noqa: E402
from plugins import long_term_memory  # noqa: E402

TMP = pathlib.Path(tempfile.mkdtemp())
mm.MEMORY_PATH = TMP / "long_term.json"
mm.BASE_DIR = TMP
transcript.DIR = TMP / "conversations"
semantic.engine = lambda: semantic._BUILTIN
semantic.warm = lambda: None
extract.enabled = lambda: True
TODAY = dt.date.today()
asked_model = []
answer = [None]
gemini.as_json = lambda prompt, **k: asked_model.append(prompt) or answer[0]


def ago(days):
    return (TODAY - dt.timedelta(days=days)).isoformat()


def fact(value, days=1, **more):
    return {"value": value, "updated": ago(days), **more}


def start(**cats):
    for p in TMP.glob("long_term*"):
        p.unlink()
    asked_model.clear()
    answer[0] = None
    mm.save_memory({**mm._empty_memory(), **cats})


def test_finds_what_matters_and_leaves_the_rest():
    start(identity={"city": fact("Singapore", 2), "home_city": fact("Pune", 90)},
          preferences={"coffee": fact("likes strong black coffee", 40), "hot_drinks": fact("does not like strong black coffee", 3),
                       "breakfast": fact("usually has oats with banana for breakfast", 5), "morning_food": fact("has oats with banana for breakfast usually", 2),
                       "tea": fact("likes green tea in the morning"), "tea_evening": fact("likes mint tea in the evening")},
          relationships={"ayse_city": fact("Ayse lives and works in Delft"), "wei_city": fact("Wei lives and works in Delft")},
          wishes={"japan": fact("visit Japan in March 2025")},
          projects={"thesis": fact("writing a thesis on option pricing", 200)},
          notes={"bus_a": fact("bus 95 leaves from the east gate"), "bus_b": fact("bus 96 leaves from the east gate")})
    got = {tuple(sorted(f["key"] for f in i["facts"])): i for i in review._all(mm.load_memory(), TODAY)}
    assert set(got) == {("city", "home_city"), ("coffee", "hot_drinks"), ("breakfast", "morning_food"), ("japan",), ("thesis",)}, set(got)
    assert [i["kind"] for i in review.items()] == ["conflict", "conflict", "old", "repeat", "old"]
    assert got["coffee", "hot_drinks"]["facts"][0]["key"] == "hot_drinks"       # the newest first
    assert len(review.items(limit=2)) == 2
    before = mm.MEMORY_PATH.read_bytes()
    review.items()
    assert mm.MEMORY_PATH.read_bytes() == before


def only():
    (item,) = review.items()
    return item


def test_each_answer_does_what_it_says():
    pair = {"coffee": fact("likes black coffee", 40), "drinks": fact("hates black coffee", 3)}
    start(preferences=dict(pair))
    review.settle(only()["id"], "newer")
    m = mm.load_memory()["preferences"]
    assert list(m) == ["drinks"] and m["drinks"]["was"][0]["value"] == "likes black coffee" and m["drinks"]["updated"] == ago(0)

    start(preferences=dict(pair))
    review.settle(only()["id"], "older")
    m = mm.load_memory()
    assert list(m["preferences"]) == ["coffee"] and m["preferences"]["coffee"]["updated"] == ago(0)
    assert recall.is_forgotten(m, "drinks", "hates black coffee") and not review.items()

    start(preferences=dict(pair))
    ident = only()["id"]
    review.settle(ident, "keep")
    assert len(mm.load_memory()["preferences"]) == 2 and not review.items()
    try:
        review.settle(ident, "older")
        assert False
    except LookupError:
        pass
    mm.update_memory({"preferences": {"drinks": "dislikes black coffee"}})        # it says something else now
    assert only()["id"] != ident

    start(wishes={"japan": fact("visit Japan in March 2025")})
    review.settle(only()["id"], "keep")
    assert mm.load_memory()["wishes"] and not review.items()
    start(wishes={"japan": "visit Japan in March 2025"})                               # an entry that is only text
    try:
        review.settle(only()["id"], "merge")
        assert False
    except ValueError:
        pass
    assert mm.load_memory()["wishes"]
    review.settle(only()["id"], "gone")
    assert not mm.load_memory()["wishes"]


def test_the_model_only_points():
    start(preferences={"diet": fact("vegetarian", 30), "dinner": fact("his favourite dinner is steak", 2), "music": fact("jazz", 4)},
          identity={"age": fact("22 years old", 300)})
    rows = sorted(review._rows(mm.load_memory()), key=lambda r: mm.load_memory()[r[0]][r[1]]["updated"], reverse=True)
    n = {k: i for i, (_c, k, _v) in enumerate(rows, 1)}
    answer[0] = [{"kind": "conflict", "facts": [n["diet"], n["dinner"]]}, {"kind": "old", "facts": [n["age"]]},
                 {"kind": "conflict", "facts": [1, 1]}, {"kind": "old", "facts": [99]}, {"kind": "burn", "facts": [1]}, "x",
                 {"kind": "old", "facts": ["1"]}, {"kind": "old", "facts": [True]}]
    assert review.look() and not review.look() and len(asked_model) == 1               # once a week
    assert [i["kind"] for i in review.items()] == ["conflict", "old"]
    assert "vegetarian" not in str(mm.load_memory()["checkup"])                         # no copies of the facts
    recall.forget("steak")
    assert [i["facts"][0]["key"] for i in review.items()] == ["age"] and "dinner" not in str(mm.load_memory()["checkup"])
    mm.update_memory({"identity": {"age": "23 years old"}})
    assert not review.items()                                                           # changed since it looked
    start(notes={"a": fact("one"), "b": fact("two")})
    assert not review.look() and review.look() is False and len(asked_model) == 2       # no answer: tried again
    extract.enabled = lambda: False
    try:
        assert not review.look() and len(asked_model) == 2                              # learning is switched off
    finally:
        extract.enabled = lambda: True


def test_offered_once_a_week_and_only_for_something_new():
    told, real = [], addons.notify
    result = ["dropped"]

    def notify(title, text, instruction, **k):
        told.append((text, instruction, k))
        if result[0] == "said":
            k["on_told"]()
        return result[0]
    addons.notify = notify
    try:
        start(preferences={"music": fact("jazz")})
        assert review.offer() == "" and not told                                        # nothing to look at
        mm.update_memory({"wishes": {"japan": "visit Japan in March 2025"}})
        assert review.offer() == "dropped" and review.offer() == "dropped"              # no good moment: again later
        result[0] = "said"
        assert review.offer() == "said" and review.offer() == ""
        text, instruction, k = told[-1]
        assert "1 thing I remember" in text and "Japan" not in text + instruction and not k["phone"] and k["level"] == "low"
        assert checkup.question_of_the_day() is None                                    # not two memory questions in a day
        n = len(told)
        assert review.offer(TODAY + dt.timedelta(days=8)) == "" and len(told) == n       # the same one, not answered
        mm.update_memory({"wishes": {"rome": "see Rome in May 2025"}})
        result[0] = "card"
        assert review.offer(TODAY + dt.timedelta(days=8)) == "card" and review.offer(TODAY + dt.timedelta(days=9)) == ""
    finally:
        addons.notify = real


def test_by_voice():
    start(wishes={"japan": fact("visit Japan in March 2025")})
    out = long_term_memory.run({"action": "review"})
    ident = only()["id"]
    assert ident in out and "Japan" in out and "gone" in out
    assert "failed" in long_term_memory.run({"action": "review_answer", "query": ident, "choice": "merge"}).lower()
    assert mm.load_memory()["wishes"]
    long_term_memory.run({"action": "review_answer", "query": ident, "choice": "gone"})
    assert not mm.load_memory()["wishes"]
    assert "failed" in long_term_memory.run({"action": "review_answer", "query": ident, "choice": "gone"}).lower()
    assert injection_guard.RISKY["long_term_memory"]({"action": "review_answer"}, "review_answer")


def test_a_large_memory_is_quick():
    start(notes={f"n{i}": fact(f"note number {i} about thing {i * 7} and place {i * 13}", i % 300) for i in range(800)})
    t = time.time()
    review.items()
    assert time.time() - t < 3


def test_in_the_panel():
    try:
        from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QWidget
    except ImportError:
        print("     (no PyQt6 here, panel not drawn)")
        return
    app = QApplication.instance() or QApplication([])
    from gui.overlays import MemoryOverlay
    start(wishes={"japan": fact("visit Japan in March 2025")}, preferences={"coffee": fact("likes black coffee", 40), "drinks": fact("hates black coffee", 3)})
    home = QWidget()
    home.resize(900, 760)
    home.show()
    ov = MemoryOverlay(home)
    ov.show()

    def turn(until):
        end = time.time() + 5
        while not until() and time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        assert until()

    def texts():
        return [w.text() for w in ov._scroll.widget().findChildren(QLabel)]

    def press(name):
        next(b for b in ov._scroll.widget().findChildren(QPushButton) if b.text() == name).click()
    turn(lambda: "WORTH A LOOK · 2" in texts())
    if os.environ.get("SHOT"):
        ov.grab().save(os.environ["SHOT"])
    press("THE SECOND")
    turn(lambda: "WORTH A LOOK · 1" in texts())
    assert list(mm.load_memory()["preferences"]) == ["coffee"]
    press("NO, FORGET IT")
    turn(lambda: not any("WORTH" in t for t in texts()))
    assert not mm.load_memory()["wishes"]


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
