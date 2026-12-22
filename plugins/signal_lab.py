"""
plugins/signal_lab.py — spectra, peaks, smoothing and filters for measured data.

    "What frequencies are in scope.csv?"                 action=spectrum
    "Find the peaks in the XRD scan and their widths"    action=peaks
    "Smooth that" / "with a 21 point window"             action=smooth window=21
    "Low-pass it at 50 hertz" / "remove the mains hum"   action=filter high=50 / notch=50
    "Differentiate / integrate the signal"               action=derivative / integrate

Files are found the same way as in data_lab (a name, "that", the clipboard, or the newest
data file). x is the time column unless a sample rate is given. Results that are
a new curve are also saved as CSV beside the chart, in reports/signal_lab/.
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import numpy as np

from plugins import _plot, _signal as sg
from plugins import data_lab as dl

OUT_DIR = Path(__file__).resolve().parent.parent / "reports" / "signal_lab"
MIN_POINTS = 8

PLUGIN = {
    "name": "signal_lab",
    "description": (
        "Signal processing on a measured data file (CSV, TXT, XLSX or the clipboard): spectrum = FFT amplitude "
        "spectrum with the main frequencies; peaks = positions, heights and widths (FWHM) of peaks in any x-y scan; "
        "smooth = Savitzky-Golay; filter = low-pass (high=cutoff), high-pass (low=cutoff), band-pass (both) or "
        "notch (one frequency, e.g. 50 for mains hum); derivative; integrate (area). Shows a chart and saves the new "
        "curve as CSV. Statistics, plain plots and curve fits are data_lab."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["spectrum", "peaks", "smooth", "filter", "derivative", "integrate"]},
            "file": {"type": "STRING", "description": "File name, path, 'clipboard' or 'that'. Empty = last or newest"},
            "x": {"type": "STRING", "description": "Time or x column, name or number. Default: the first"},
            "y": {"type": "STRING", "description": "Signal column. Default: the second"},
            "sample_rate": {"type": "NUMBER", "description": "Samples per second, when there is no time column"},
            "low": {"type": "NUMBER", "description": "filter: remove below this frequency"},
            "high": {"type": "NUMBER", "description": "filter: remove above this frequency"},
            "notch": {"type": "NUMBER", "description": "filter: remove this one frequency"},
            "window": {"type": "INTEGER", "description": "smooth / derivative: window in points"},
            "prominence": {"type": "NUMBER", "description": "peaks: how far a peak must stand out, in y units"},
            "x_min": {"type": "NUMBER", "description": "Use only data from this x"},
            "x_max": {"type": "NUMBER", "description": "Use only data up to this x"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "FFT, peaks, smoothing, filters, derivative and area of a data file.",
}


def _num(p: dict, key: str) -> float | None:
    v = p.get(key)
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number, not '{v}'")


def _unit(name: str) -> str:
    m = re.search(r"[(\[/]\s*([^)\]]+?)\s*[)\]]?\s*$", name or "")
    return m.group(1) if m and re.search(r"[(\[/]", name) else ""


def _freq_unit(xname: str) -> str:
    u = _unit(xname).lower()
    return {"s": "Hz", "sec": "Hz", "seconds": "Hz", "ms": "kHz", "us": "MHz", "µs": "MHz", "ns": "GHz"}.get(
        u, f"1/{u}" if u else "per x unit")


def load(p: dict) -> dict:
    where, _how = dl.resolve_file(str(p.get("file") or ""))
    if where is None:
        raise ValueError("I couldn't find that data file")
    t = dl.load_table(where)
    dl._remember(str(where))
    cols = t.numeric()
    if not cols:
        raise ValueError(f"{t.source} has no numeric columns")
    rate = _num(p, "sample_rate")
    if rate is not None and rate <= 0:
        raise ValueError("the sample rate must be positive")
    if rate or len(cols) == 1:
        ref = str(p.get("y") or "")
        yi = t.find(ref) if ref else cols[-1]
        if yi is None:
            raise ValueError(f"there is no column '{ref}'")
        y = t.cols[yi]
        x = np.arange(y.size) / (rate or 1.0)
        xname = "Time (s)" if rate else "sample"
    else:
        xi, yi = dl._pick_xy(t, str(p.get("x") or ""), str(p.get("y") or ""))
        x, y, xname = t.cols[xi], t.cols[yi], t.names[xi]
    x, y = sg.fill_gaps(np.asarray(x, float), np.asarray(y, float))
    lo, hi = _num(p, "x_min"), _num(p, "x_max")
    keep = (x >= (lo if lo is not None else -np.inf)) & (x <= (hi if hi is not None else np.inf))
    x, y = x[keep], y[keep]
    if x.size < MIN_POINTS:
        raise ValueError(f"only {x.size} usable points; at least {MIN_POINTS} are needed")
    return {"x": x, "y": y, "xname": xname, "yname": t.names[yi], "source": t.source}


def _out(source: str, kind: str, ext: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", source)[:40] or "signal"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUT_DIR / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{safe}-{kind}{ext}"


def _save(d: dict, kind: str, y: np.ndarray, name: str) -> Path:
    path = _out(d["source"], kind, ".csv")
    head = ",".join('"' + n.replace('"', "'") + '"' for n in (d["xname"], d["yname"], name))
    np.savetxt(path, np.column_stack([d["x"], d["y"], y]), delimiter=",", header=head, comments="",
               fmt="%.10g", encoding="utf-8")
    return path


def _auto_window(n: int) -> int:
    return max(5, min(51, n // 50)) | 1


def _gap(d: dict) -> str:
    """'' or a warning that spacing was uneven."""
    return " The x spacing is uneven, so it was resampled evenly first." if d.get("resampled") else ""


def _even(d: dict) -> float:
    d["x"], d["y"], step, d["resampled"] = sg.even(d["x"], d["y"])
    return step


def _thin(x: np.ndarray, y: np.ndarray, buckets: int = 900) -> tuple[np.ndarray, np.ndarray]:
    """The lowest and highest point of each stretch. The chart draws at most 2000 points by
    skipping the rest, and a sharp line in a long recording would be skipped with them."""
    if y.size <= 2 * buckets:
        return x, y
    edges = np.linspace(0, y.size, buckets + 1).astype(int)
    keep = [np.unique([a + int(np.argmin(y[a:b])), a + int(np.argmax(y[a:b]))])
            for a, b in zip(edges[:-1], edges[1:])]
    i = np.concatenate(keep)
    return x[i], y[i]


def do_spectrum(d: dict, p: dict):
    step = _even(d)
    f, a = sg.spectrum(d["y"], step)
    unit = _freq_unit(d["xname"])
    peaks = sorted(sg.find_peaks(f, a, prominence=0.05 * float(a[1:].max() or 1)), key=lambda k: -k["height"])[:6]
    for k in peaks:
        k["f"] = sg.refine(f, a, k["i"])
    img = _plot.lines(_out(d["source"], "spectrum", ".png"), [(*_thin(f, a), "")], title=f"Spectrum of {d['yname']}",
                      xlabel=f"Frequency ({unit})", ylabel="Amplitude",
                      marks=[(k["f"], k["height"], f"{k['f']:.4g}") for k in peaks[:4]])
    lines = [f"{k['f']:.5g} {unit}   amplitude {k['height']:.4g}" for k in peaks]
    text = ("Main frequencies\n" + ("\n".join(lines) or "none stand out")
            + f"\n\nResolution {f[1]:.3g} {unit}, highest visible {f[-1]:.5g} {unit}, {d['y'].size} points")
    spoken = (f"The strongest frequency in {d['yname']} is {peaks[0]['f']:.4g} {unit}"
              + (f", then {peaks[1]['f']:.4g}" if len(peaks) > 1 else "") + "." if peaks
              else "No single frequency stands out.")
    return text, spoken + _gap(d), img


def do_peaks(d: dict, p: dict):
    found = sg.find_peaks(d["x"], d["y"], _num(p, "prominence"))
    img = _plot.lines(_out(d["source"], "peaks", ".png"), [(*_thin(d["x"], d["y"]), "")], title=f"Peaks in {d['yname']}",
                      xlabel=d["xname"], ylabel=d["yname"],
                      marks=[(k["x"], k["height"], f"{k['x']:.4g}") for k in found])
    if not found:
        return ("No peaks stand out. Give a smaller prominence to see lower ones.",
                "No peaks stand out from the noise.", img)
    text = "position      height       width (FWHM)\n" + "\n".join(
        f"{k['x']:<13.6g} {k['height']:<12.5g} {k['fwhm']:.4g}" for k in found)
    top = max(found, key=lambda k: k["prominence"])
    return text, (f"{len(found)} peak{'s' if len(found) != 1 else ''}. The strongest is at {top['x']:.5g}, "
                  f"height {top['height']:.4g}, width {top['fwhm']:.3g}."), img


def _curve(d: dict, kind: str, new: np.ndarray, label: str, both: bool, note: str, spoken: str):
    series = [(*_thin(d["x"], new), label)]
    if both:
        series.insert(0, (*_thin(d["x"], d["y"]), d["yname"]))
    img = _plot.lines(_out(d["source"], kind, ".png"), series, title=f"{label} of {d['yname']}",
                      xlabel=d["xname"], ylabel=d["yname"] if both else label)
    csv = _save(d, kind, new, label)
    return f"{note}\n\nData saved: {csv}", spoken + _gap(d), img


def do_smooth(d: dict, p: dict):
    _even(d)
    w = int(_num(p, "window") or _auto_window(d["y"].size)) | 1
    new = sg.savgol(d["y"], max(3, w))
    left = float(np.std(d["y"] - new))
    return _curve(d, "smooth", new, "Smoothed", True, f"Savitzky-Golay, {max(3, w)} points, quadratic\n"
                  f"Removed (standard deviation): {left:.4g}",
                  f"Smoothed with a {max(3, w)} point window. The part removed has a standard deviation of {left:.3g}.")


def do_filter(d: dict, p: dict):
    step = _even(d)
    low, high, notch = _num(p, "low"), _num(p, "high"), _num(p, "notch")
    unit = _freq_unit(d["xname"])
    if notch:
        new = sg.butterworth(d["y"], step, notch * 0.96, notch * 1.04, order=2, stop=True)
        what = f"Notch at {notch:g} {unit}"
    elif low or high:
        new = sg.butterworth(d["y"], step, low, high)
        what = (f"Band-pass {low:g} to {high:g} {unit}" if low and high else
                f"High-pass at {low:g} {unit}" if low else f"Low-pass at {high:g} {unit}")
    else:
        raise ValueError("tell me what to remove: a low cutoff, a high cutoff or a notch frequency")
    return _curve(d, "filter", new, "Filtered", True, f"{what}, 4th order Butterworth, no delay"
                  if not notch else f"{what}, no delay", f"{what} applied.")


def do_derivative(d: dict, p: dict):
    step = _even(d)
    w = max(3, int(_num(p, "window") or 5) | 1)
    new = sg.savgol(d["y"], w, 2, 1, step)
    i = int(np.argmax(np.abs(new)))
    return _curve(d, "derivative", new, "Derivative", False,
                  f"Slope from a {w} point window\nSteepest: {new[i]:.5g} at x = {d['x'][i]:.5g}",
                  f"The steepest slope is {new[i]:.4g}, at {d['x'][i]:.4g}.")


def do_integrate(d: dict, p: dict):
    new = sg.cumulative(d["x"], d["y"])
    return _curve(d, "integral", new, "Integral", False,
                  f"Area from {d['x'][0]:.6g} to {d['x'][-1]:.6g}: {new[-1]:.7g}",
                  f"The area from {d['x'][0]:.4g} to {d['x'][-1]:.4g} is {new[-1]:.5g}.")


ACTIONS = {"spectrum": do_spectrum, "fft": do_spectrum, "peaks": do_peaks, "smooth": do_smooth,
           "filter": do_filter, "derivative": do_derivative, "integrate": do_integrate}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    fn = ACTIONS.get(str(p.get("action") or "").strip().lower())
    if fn is None:
        return "I can do spectrum, peaks, smooth, filter, derivative or integrate. Which one?"
    try:
        d = load(p)
        text, spoken, img = fn(d, p)
    except ValueError as e:
        return f"I can't do that: {e}."
    except Exception as e:
        return f"The signal lab hit an error: {e}"
    if player is not None:
        try:
            title = f"SIGNAL LAB · {d['source']}"
            player.show_content(title, text)
            player.show_image(str(img), title)
        except Exception:
            pass
    return spoken
