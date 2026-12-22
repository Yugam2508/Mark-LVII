"""
plugins/_signal.py — signal processing with numpy only, for signal_lab.

scipy is not part of the install, so the few methods signal_lab needs are here:
amplitude spectra, peak finding by prominence with widths, Savitzky-Golay smoothing
and zero-phase Butterworth filtering (applied to the spectrum, so nothing is delayed).
"""
from __future__ import annotations

import math

import numpy as np


def fill_gaps(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Rows where either column is missing are dropped; the rest is sorted by x."""
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    order = np.argsort(x, kind="stable")
    return x[order], y[order]


def sampling(x: np.ndarray) -> tuple[float, float]:
    """(median step, worst relative deviation from it)."""
    d = np.diff(x)
    step = float(np.median(d))
    if step <= 0:
        raise ValueError("the time column does not increase")
    return step, float(np.max(np.abs(d - step)) / step)


def even(x: np.ndarray, y: np.ndarray, tolerance: float = 0.02) -> tuple[np.ndarray, np.ndarray, float, bool]:
    """(x, y, step, resampled?). An FFT needs even spacing; uneven data is interpolated onto it."""
    step, dev = sampling(x)
    if dev <= tolerance:
        return x, y, float((x[-1] - x[0]) / (x.size - 1)), False
    n = int(round((x[-1] - x[0]) / step)) + 1
    if n > 5_000_000:
        raise ValueError("the time column is too uneven to resample")
    grid = np.linspace(x[0], x[-1], n)
    return grid, np.interp(grid, x, y), float(grid[1] - grid[0]), True


def spectrum(y: np.ndarray, step: float, window: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """(frequency, amplitude): a sine of amplitude A on a bin gives a peak of height A."""
    n = y.size
    y = y - y.mean()
    w = np.hanning(n + 1)[:-1] if window else np.ones(n)        # periodic Hann
    amp = np.abs(np.fft.rfft(y * w)) / w.sum()
    amp[1:] *= 2
    if n % 2 == 0:
        amp[-1] /= 2
    return np.fft.rfftfreq(n, step), amp


def refine(f: np.ndarray, a: np.ndarray, i: int) -> float:
    """The peak's frequency between bins, from a parabola through the log of three points."""
    if not 0 < i < a.size - 1 or min(a[i - 1], a[i], a[i + 1]) <= 0:
        return float(f[i])
    l, c, r = np.log(a[i - 1:i + 2])
    den = l - 2 * c + r
    shift = 0.5 * (l - r) / den if den < 0 else 0.0
    return float(f[i] + shift * (f[1] - f[0]))


def _prominence(y: np.ndarray, i: int) -> float:
    """How far one has to come down from this peak before climbing to a higher one."""
    higher = np.flatnonzero(y[:i] > y[i])
    left = y[higher[-1] if higher.size else 0:i + 1].min()
    higher = np.flatnonzero(y[i + 1:] > y[i])
    right = y[i:i + 2 + higher[0] if higher.size else y.size].min()
    return float(y[i] - max(left, right))


def find_peaks(x: np.ndarray, y: np.ndarray, prominence: float | None = None, limit: int = 20) -> list[dict]:
    """Local maxima that stand out by `prominence` (default: 10% of the range, or 5x the noise)."""
    if y.size < 3:
        return []
    if prominence is None:
        # Second differences: a smooth signal nearly vanishes in them, noise does not.
        noise = 1.4826 * float(np.median(np.abs(np.diff(y, 2)))) / math.sqrt(6)
        span = float(np.ptp(y))
        prominence = min(max(0.1 * span, 5 * noise), 0.5 * span)
    out, i = [], 1
    while i < y.size - 1:
        if y[i] > y[i - 1]:
            j = i
            while j < y.size - 1 and y[j + 1] == y[i]:
                j += 1                                  # a flat top counts once, at its middle
            if j < y.size - 1 and y[j + 1] < y[i]:
                k = (i + j) // 2
                p = _prominence(y, k)
                if p >= prominence and p > 0:
                    out.append({"i": k, "x": float(x[k]), "height": float(y[k]), "prominence": p,
                                "fwhm": _width(x, y, k, y[k] - p / 2)})
            i = j
        i += 1
    out.sort(key=lambda d: -d["prominence"])
    return sorted(out[:limit], key=lambda d: d["x"])


def _width(x: np.ndarray, y: np.ndarray, i: int, level: float) -> float:
    def cross(step: int) -> float:
        j = i
        while 0 <= j + step < y.size and y[j + step] > level:
            j += step
        k = j + step
        if not 0 <= k < y.size:
            return float(x[j])
        t = (y[j] - level) / (y[j] - y[k])
        return float(x[j] + t * (x[k] - x[j]))
    return cross(1) - cross(-1)


def savgol(y: np.ndarray, window: int, order: int = 2, deriv: int = 0, step: float = 1.0) -> np.ndarray:
    """Savitzky-Golay: a polynomial fitted in a sliding window. Peaks keep their height far
    better than with a moving average. The ends use the first and last window's own fit."""
    window = int(window) | 1
    order = min(order, window - 1)
    if window > y.size:
        raise ValueError(f"the window ({window} points) is longer than the data ({y.size})")
    h = window // 2
    t = np.arange(-h, h + 1, dtype=float)
    pinv = np.linalg.pinv(np.vander(t, order + 1, increasing=True))
    scale = math.factorial(deriv) / step ** deriv
    out = np.empty_like(y, dtype=float)
    out[h:y.size - h] = np.convolve(y, pinv[deriv][::-1], "valid") * scale
    for chunk, where, at in ((y[:window], slice(0, h), t[:h]),
                             (y[-window:], slice(y.size - h, y.size), t[h + 1:])):
        c = np.polynomial.polynomial.polyder(pinv @ chunk, deriv) if deriv else pinv @ chunk
        out[where] = np.polynomial.polynomial.polyval(at, c) / step ** deriv
    return out


def butterworth(y: np.ndarray, step: float, low: float | None, high: float | None, order: int = 4,
                stop: bool = False) -> np.ndarray:
    """Keep low..high Hz (either may be None), or remove that band when `stop`. Zero phase."""
    nyq = 0.5 / step
    for f in (low, high):
        if f is not None and not 0 < f < nyq:
            raise ValueError(f"a cutoff must be between 0 and {nyq:.6g} (half the sampling rate)")
    if low and high and low >= high:
        raise ValueError("the lower cutoff must be below the upper one")
    n = y.size
    pad = min(n - 1, max(16, n // 2))
    base = y.mean()
    ext = np.concatenate([2 * y[0] - y[pad:0:-1], y, 2 * y[-1] - y[-2:-pad - 2:-1]]) - base
    f = np.fft.rfftfreq(ext.size, step)
    with np.errstate(divide="ignore", over="ignore"):
        if stop:
            f0, bw = math.sqrt(low * high), high - low
            r = np.abs(f * bw / np.where(f == f0, np.nan, f0 ** 2 - f ** 2))
            gain = np.where(np.isnan(r), 0.0, 1 / np.sqrt(1 + np.nan_to_num(r, nan=0.0) ** (2 * order)))
        else:
            gain = np.ones_like(f)
            if high:
                gain = gain / np.sqrt(1 + (f / high) ** (2 * order))
            if low:
                gain = gain * np.where(f > 0, 1 / np.sqrt(1 + (low / np.where(f > 0, f, 1)) ** (2 * order)), 0.0)
    out = np.fft.irfft(np.fft.rfft(ext) * gain, ext.size)[pad:pad + n]
    return out if (low and not stop) else out + base


def cumulative(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Running trapezoid integral, starting at 0."""
    return np.concatenate([[0.0], np.cumsum(np.diff(x) * (y[1:] + y[:-1]) / 2)])
