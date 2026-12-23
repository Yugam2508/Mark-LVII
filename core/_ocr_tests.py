"""
Text recognition:  python -m core._ocr_tests

The order lines are read in, and the process they are read in, need no engine. When one is there
(CI installs RapidOCR, and Windows has its own), it reads real pictures: straight, on its side,
upside down, and as a scanned PDF.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import ocr                                                 # noqa: E402

FAILS: list[str] = []
TEXT = ["The tenant pays a deposit of", "twenty four hundred dollars", "before moving into the flat",
        "Water and power are included", "Smoking is never allowed here"]


def check(name: str, cond, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" and not cond else ""))
    if not cond:
        FAILS.append(name)


def line(text: str, x: float, y: float, w: float = 0, lean: float = 0.0) -> ocr.Line:
    w = w or len(text) * 10
    return ocr.Line(text, 0.9, [[x, y], [x + w, y + w * lean], [x + w, y + w * lean + 20], [x, y + 20]])


def order() -> None:
    check("nothing gives nothing", ocr.in_order([]) == "")
    left = [line(f"left column line {i}", 50, 200 + 30 * i, 400) for i in range(6)]
    right = [line(f"right column line {i}", 520, 207 + 30 * i, 400) for i in range(6)]
    got = ocr.in_order([*right, line("Title over both columns", 200, 100, 600), *left]).split("\n")
    check("columns are read one after the other", got[0].startswith("Title") and got[1] == "left column line 0"
          and got[7] == "right column line 0", got)
    table = [line(t, x, 100 + 40 * i, 90) for i in range(4) for t, x in ((f"item{i}", 50), (f"{i} dollars", 400))]
    check("a table is read by its rows", ocr.in_order(table).split("\n")[2] == "item2  2 dollars", ocr.in_order(table))
    lean = 0.05
    tilted = [line(f"{w} {i}", 50 + 300 * j, 100 + 32 * i + 300 * j * lean, 120, lean)
              for i in range(5) for j, w in enumerate(("first half", "second half"))]
    check("a crooked page is straightened", ocr.in_order(tilted).split("\n")[3] == "first half 3  second half 3",
          ocr.in_order(tilted))


def draw(lines: list[str], size: int = 44):
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (1240, 900), "white")
    d = ImageDraw.Draw(im)
    for i, t in enumerate(lines):
        d.text((120, 120 + i * 100), t, fill=(20, 20, 20), font=ImageFont.load_default(size))
    return im


def same(text: str) -> float:
    """The share of the words that came out, in order."""
    from difflib import SequenceMatcher
    want, got = " ".join(TEXT).lower().split(), text.lower().split()
    return sum(m.size for m in SequenceMatcher(None, want, got, autojunk=False).get_matching_blocks()) / len(want)


def real(folder: Path) -> None:
    im = draw(TEXT)
    turned = {"straight.png": im, "side.png": im.rotate(90, expand=True), "head.png": im.rotate(180)}
    for name, i in turned.items():
        i.save(folder / name)
    im.save(folder / "scan.pdf", save_all=True, append_images=[draw(["Nothing on this page", "but a few words", "to read"])])
    draw([]).save(folder / "empty.png")
    (folder / "broken.png").write_bytes(b"not a picture")
    if not ocr.engine():
        print("     no engine here: real pictures are not tried")
        return
    print(f"     engine: {ocr.engine()}")
    with ocr.Reader() as r:
        check("the engine starts in its own process", r.works())
        for name in turned:
            if name == "head.png" and ocr.engine() == "windows":
                continue                                    # Windows' own can't tell
            got = r.read(str(folder / name))
            check(f"reads {name}", same(got.text) > 0.9, got)
        check("reads a page of a scanned PDF", same(r.read(str(folder / "scan.pdf"), 1).text) > 0.9)
        check("an empty page gives nothing", r.read(str(folder / "empty.png")).text == "")
        try:
            r.read(str(folder / "broken.png"))
            check("a damaged picture is an error", False)
        except RuntimeError:
            check("a damaged picture is an error", True)
        r._p.kill()
        r._p.wait()
        check("it starts again after a crash", same(r.read(str(folder / "straight.png")).text) > 0.9)
    check("and it is gone afterwards", r._p is None)
    if sys.platform == "win32" and ocr.engine() != "windows":
        from plugins._winps import PSError
        try:
            got = ocr.in_order(ocr._windows()(ocr._picture(str(folder / "straight.png"), 0)))
        except PSError as e:
            print(f"     Windows' own recognition is not installed here: {e}")
        else:
            check("Windows' own recognition reads it too", same(got) > 0.9, got)


def main() -> int:
    order()
    with tempfile.TemporaryDirectory() as t:
        real(Path(t).resolve())
    print(f"\n{len(FAILS)} FAILED: {', '.join(FAILS)}" if FAILS else "\nALL PASSED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
