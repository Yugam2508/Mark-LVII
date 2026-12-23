"""
core/ocr.py — text recognition on this computer: scanned PDF pages, photos of notes, screenshots.

Free and offline. Two engines, the better one first:

    rapidocr   PP-OCR models in ONNX Runtime; they come inside the package, nothing is downloaded
               later. Reads crooked photos and tidy handwriting. setup.py and "get ready to work
               offline" install it (PACKAGES, without its opencv-python-headless, which would
               overwrite the opencv-python that is already here).
    windows    The recogniser built into Windows 10 and 11, through PowerShell. Printed text only,
               but it is always there.

The reading happens in a process of its own (`Reader`): it holds up to 800 MB while it works, runs
at the lowest priority on half of the cores, and a picture that crashes it takes nothing else along.
Recognised text can be wrong, so callers say where it came from.
"""
from __future__ import annotations

import json
import math
import os
import queue
import statistics
import subprocess
import sys
import tempfile
import threading
from importlib.util import find_spec
from pathlib import Path
from typing import NamedTuple, Optional

PACKAGES = ["onnxruntime", "pyclipper", "six", "Shapely", "PyYAML", "tqdm", "omegaconf>=2.3", "requests", "colorlog"]
NO_DEPS = ["rapidocr>=3.10,<4"]
SIZE_MB = 60
MAX_SIDE = 2600                 # A4 at 220 dpi; more makes it slower, not better
MIN_SCORE = 0.6                 # below this a line is mostly invented
PAGE_TIMEOUT_S = 180.0
_IDLE = 0x40                    # IDLE_PRIORITY_CLASS; PowerShell started from there inherits it
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Line(NamedTuple):
    text: str
    score: float
    box: list           # four corners, clockwise from the top left of the text


class Page(NamedTuple):
    text: str
    sure: float         # 0-1, averaged over the letters


def engine() -> str:
    """'rapidocr', 'windows' or '' when this computer can't read pictures."""
    if find_spec("rapidocr") and find_spec("onnxruntime") and find_spec("cv2"):
        return "rapidocr"
    return "windows" if sys.platform == "win32" else ""


def pip_arguments() -> list[list[str]]:
    """What `python -m pip` is called with to install the better engine, one after the other."""
    pip = ["install", "--disable-pip-version-check"]
    return [pip + PACKAGES, pip + ["--no-deps", *NO_DEPS]]


def install() -> str:
    """Install the better engine. '' when it worked, else why not."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").is_file():
        exe = exe.parent / "python.exe"
    for args in pip_arguments():
        try:
            r = subprocess.run([str(exe), "-m", "pip", *args, "-q"], capture_output=True, text=True, timeout=900, creationflags=_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as e:
            return type(e).__name__
        if r.returncode != 0:
            return (r.stderr or r.stdout or "pip failed").strip()[-200:]
    import importlib
    importlib.invalidate_caches()
    return ""


# ── the order to read lines in ────────────────────────────────────────────────

def in_order(lines: list[Line]) -> str:
    """The lines as a person reads them: straightened, column by column, row by row."""
    if not lines:
        return ""
    angles = [math.atan2(l.box[1][1] - l.box[0][1], l.box[1][0] - l.box[0][0]) for l in lines if len(l.text) > 5]
    a = -statistics.median(angles) if angles else 0.0
    if abs(a) > 0.35:
        a = 0.0
    flat = []
    for l in lines:
        pts = [(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)) for x, y in l.box]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        flat.append((min(xs), min(ys), max(xs), max(ys), l.text))
    high = statistics.median(b[3] - b[1] for b in flat) or 1.0
    return "\n".join(_block(flat, high))


def _gap(boxes: list, lo: int, hi: int, least: float) -> Optional[float]:
    """The middle of the widest empty strip across `boxes`, if one is at least that wide."""
    best, reach = (least, None), None
    for b in sorted(boxes, key=lambda b: b[lo]):
        if reach is not None and b[lo] - reach > best[0]:
            best = (b[lo] - reach, (b[lo] + reach) / 2)
        reach = b[hi] if reach is None else max(reach, b[hi])
    return best[1]


def _block(boxes: list, high: float) -> list[str]:
    if len(boxes) >= 6:
        x = _gap(boxes, 0, 2, high * 0.8)
        if x is not None:
            sides = [b for b in boxes if b[0] < x], [b for b in boxes if b[0] >= x]
            # Columns of prose. A table has short cells, and is read row by row.
            if all(len(s) >= 3 and statistics.median(b[2] - b[0] for b in s) > 8 * high for s in sides):
                return _block(sides[0], high) + _block(sides[1], high)
        y = _gap(boxes, 1, 3, 0.0)
        if y is not None:
            return _block([b for b in boxes if b[1] < y], high) + _block([b for b in boxes if b[1] >= y], high)
    rows: list[list] = []
    for b in sorted(boxes, key=lambda b: b[1] + b[3]):
        mid = (b[1] + b[3]) / 2
        if rows and abs(mid - statistics.mean((r[1] + r[3]) / 2 for r in rows[-1])) < high * 0.5:
            rows[-1].append(b)
        else:
            rows.append([b])
    return ["  ".join(b[4] for b in sorted(r)) for r in rows]


# ── reading one picture (in the process of its own) ───────────────────────────

def _picture(path: str, page: int):
    """A page of a PDF (from 1), or a picture (0), as an upright RGB image."""
    from PIL import Image, ImageOps
    if page:
        import pypdfium2
        doc = pypdfium2.PdfDocument(path)
        try:
            p = doc[page - 1]
            return p.render(scale=min(220 / 72, MAX_SIDE / max(p.get_size()))).to_pil().convert("RGB")
        finally:
            doc.close()
    with Image.open(path) as im:
        im.draft("RGB", (MAX_SIDE, MAX_SIDE))
        im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((MAX_SIDE, MAX_SIDE))
    return im


def _weight(lines: list[Line]) -> float:
    return sum(l.score ** 2 * len(l.text) for l in lines)


def _sure(lines: list[Line]) -> float:
    n = sum(len(l.text) for l in lines)
    return sum(l.score * len(l.text) for l in lines) / n if n else 0.0


def _rapid():
    from rapidocr import RapidOCR
    threads = max(1, (os.cpu_count() or 2) // 2)
    eng = RapidOCR(params={"Global.log_level": "critical", "Global.use_cls": False,
                           "EngineConfig.onnxruntime.intra_op_num_threads": min(threads, 4),
                           "EngineConfig.onnxruntime.inter_op_num_threads": 1})

    def once(im) -> list[Line]:
        import numpy as np
        r = eng(np.asarray(im)[:, :, ::-1])
        if r is None or r.boxes is None:
            return []
        return [Line(t.strip(), float(s), [[float(x), float(y)] for x, y in b])
                for b, t, s in zip(r.boxes, r.txts, r.scores) if t.strip()]

    def read(im) -> list[Line]:
        lines = once(im)
        if not lines:
            return []
        tall = [l for l in lines if math.dist(l.box[0], l.box[3]) > 1.5 * math.dist(l.box[0], l.box[1])]
        wide = [max(p[1] for p in l.box) - min(p[1] for p in l.box) > 1.5 * (
            max(p[0] for p in l.box) - min(p[0] for p in l.box)) for l in lines]
        if len(tall) > len(lines) / 2 or sum(wide) > len(lines) / 2:       # the page lies on its side
            im = im.rotate(90, expand=True)
            lines = once(im)
        if _sure(lines) < 0.85:                                            # or stands on its head
            other = once(im.rotate(180))
            if _weight(other) > _weight(lines):
                lines = other
        return lines
    return read


_WINDOWS_PS = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$m = ([System.WindowsRuntimeSystemExtensions].GetMethods() | ? { $_.Name -eq 'AsTask' -and
  $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) { $t = $m.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
$e = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $e) { throw 'Windows has no text recognition for its languages' }
$f = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync(__PATH__)) ([Windows.Storage.StorageFile])
$s = Await ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$d = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
$b = Await ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$r = Await ($e.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult])
$s.Dispose()
$out = @($r.Lines | % { $w = @($_.Words | % { $_.BoundingRect })
  @{ t = $_.Text; x = ($w | % { $_.X } | measure -Minimum).Minimum; y = ($w | % { $_.Y } | measure -Minimum).Minimum
     r = ($w | % { $_.X + $_.Width } | measure -Maximum).Maximum
     b = ($w | % { $_.Y + $_.Height } | measure -Maximum).Maximum } })
ConvertTo-Json -Compress -InputObject $out
"""


def _windows():
    from plugins import _winps

    def once(im) -> list[Line]:
        fd, name = tempfile.mkstemp(suffix=".png", prefix="jarvis-page-")
        os.close(fd)
        try:
            im.save(name, compress_level=1)
            rows = _winps.rows(_winps.run(_WINDOWS_PS.replace("__PATH__", _winps.quote(name)), timeout=90))
        finally:
            os.unlink(name)
        # It gives no certainty; 0.8 stands for "good on print, unknown here".
        return [Line(r["t"], 0.8, [[r["x"], r["y"]], [r["r"], r["y"]], [r["r"], r["b"]], [r["x"], r["b"]]])
                for r in rows if r.get("t")]

    def read(im) -> list[Line]:
        lines = once(im)
        if sum(len(l.text) for l in lines) < 20:
            lines = max([lines, once(im.rotate(90, expand=True)), once(im.rotate(270, expand=True))], key=_weight)
        return lines
    return read


_engines: dict = {}


def _load():
    """The engine to read with, loaded once."""
    if "it" not in _engines:
        name = engine()
        if not name:
            raise RuntimeError("no text recognition on this computer")
        try:
            _engines["it"] = _rapid() if name == "rapidocr" else _windows()
        except Exception:               # installed but broken, such as a DLL that is missing
            if name != "rapidocr" or sys.platform != "win32":
                raise
            _engines["it"] = _windows()
    return _engines["it"]


def read_here(path: str, page: int = 0) -> Page:
    """Read one picture in this process. Slow, and it keeps the models in memory: see Reader."""
    lines = [l for l in _load()(_picture(path, page)) if l.score >= MIN_SCORE]
    text = in_order(lines)
    if sum(any(ch.isalpha() for ch in w) and len(w) > 1 for w in text.split()) < 3:
        return Page("", 0.0)                    # a photo with a number plate in it is not a document
    return Page(text, round(_sure(lines), 3))


def _serve() -> None:
    """One request a line, one answer a line, until the other side closes."""
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)                               # whatever a library prints must not mix with the answers
    if sys.platform != "win32":
        os.nice(19)
    for line in open(0, encoding="utf-8", closefd=False):
        try:
            job = json.loads(line)
            if job["path"]:
                out = read_here(job["path"], job["page"])._asdict()
            else:
                _load()
                out = Page("", 1.0)._asdict()
        except Exception as e:
            out = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        answers.write(json.dumps(out) + "\n")
        answers.flush()


# ── the other side of it ──────────────────────────────────────────────────────

class Reader:
    """Reads pictures in a process of its own, started with the first one. Close it when done."""

    def __init__(self):
        self._p: Optional[subprocess.Popen] = None
        self._answers: queue.Queue = queue.Queue()

    def _start(self) -> None:
        self._answers = answers = queue.Queue()
        self._p = p = subprocess.Popen(
            [sys.executable, "-m", "core.ocr"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, cwd=str(Path(__file__).resolve().parent.parent),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, text=True, encoding="utf-8",
            creationflags=(_IDLE | _NO_WINDOW) if sys.platform == "win32" else 0)

        def pump():
            for line in p.stdout:
                answers.put(line)
            answers.put("")
        threading.Thread(target=pump, name="ocr-answers", daemon=True).start()

    def read(self, path: str, page: int = 0) -> Page:
        """Raises RuntimeError with the reason when this one can't be read."""
        if self._p is None or self._p.poll() is not None:
            self._start()
        try:
            self._p.stdin.write(json.dumps({"path": str(path), "page": page}) + "\n")
            self._p.stdin.flush()
            line = self._answers.get(timeout=PAGE_TIMEOUT_S)
        except (OSError, queue.Empty) as e:
            self.close()
            raise RuntimeError(f"reading stopped ({type(e).__name__})")
        if not line:
            self.close()
            raise RuntimeError("the text recognition crashed on it")
        out = json.loads(line)
        if "error" in out:
            raise RuntimeError(out["error"])
        return Page(**out)

    def works(self) -> bool:
        """Whether there is an engine that starts. Then a failure is about the picture, not about this PC."""
        try:
            return self.read("").sure == 1.0
        except RuntimeError as e:
            print(f"[OCR] not usable here: {e}")
            return False

    def close(self) -> None:
        p, self._p = self._p, None
        if p is None:
            return
        try:
            p.stdin.close()
            p.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            p.kill()
            p.wait(5)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


if __name__ == "__main__":
    _serve()
