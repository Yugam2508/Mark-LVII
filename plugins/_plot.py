"""
plugins/_plot.py — small PNG charts drawn with Pillow, for data_lab.

matplotlib is not part of the install (it is large, and the app only needs a
quick look at a fit), so this draws the handful of chart types data_lab uses:

    scatter(...)    points, optional y error bars, optional fit curve, residuals strip
    histogram(...)  bars with a mean/±1σ marker

Colours follow the HUD: dark navy background, cyan data, amber fit. Drawn at 2x
and kept sharp on the HUD's picture surface (player.show_image).
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

BG, GRID, AXIS, TEXT = (8, 14, 26), (28, 44, 66), (90, 130, 170), (200, 225, 245)
DATA, FIT, ERR, BAD = (0, 212, 255), (255, 184, 0), (0, 150, 190), (255, 80, 90)
W, H, S = 960, 600, 2           # logical size and supersampling


def _font(px: int):
    from PIL import ImageFont
    for name in ("DejaVuSans.ttf", "segoeui.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, px * S)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size=px * S)
    except TypeError:
        return ImageFont.load_default()


def nice_ticks(lo: float, hi: float, count: int = 6) -> list[float]:
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return []
    if hi == lo:
        hi, lo = hi + 1, lo - 1
    raw = (hi - lo) / max(1, count - 1)
    mag = 10 ** math.floor(math.log10(raw))
    step = min((m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw), default=10 * mag)
    start = math.ceil(lo / step - 1e-9) * step
    out, v = [], start
    while v <= hi + step * 1e-9 and len(out) < 50:
        out.append(0.0 if abs(v) < step * 1e-9 else v)
        v += step
    return out


def _label(v: float) -> str:
    if v == 0:
        return "0"
    a = abs(v)
    if 1e-3 <= a < 1e5:
        s = f"{v:.6g}"
        return s
    return f"{v:.2g}"


class _Canvas:
    def __init__(self, title: str, xlabel: str, ylabel: str, box=(90, 60, 930, 520)):
        from PIL import Image, ImageDraw
        self.img = Image.new("RGB", (W * S, H * S), BG)
        self.d = ImageDraw.Draw(self.img)
        self.box = box
        self.title, self.xlabel, self.ylabel = title, xlabel, ylabel
        self.f_small, self.f_med, self.f_big = _font(13), _font(15), _font(19)

    def set_range(self, xs, ys, pad=0.06):
        xs, ys = np.asarray(xs, float), np.asarray(ys, float)
        xs, ys = xs[np.isfinite(xs)], ys[np.isfinite(ys)]
        x0, x1 = (float(xs.min()), float(xs.max())) if xs.size else (0.0, 1.0)
        y0, y1 = (float(ys.min()), float(ys.max())) if ys.size else (0.0, 1.0)
        dx, dy = (x1 - x0) or abs(x0) or 1.0, (y1 - y0) or abs(y0) or 1.0
        self.x0, self.x1 = x0 - pad * dx, x1 + pad * dx
        self.y0, self.y1 = y0 - pad * dy, y1 + pad * dy

    def px(self, x, y):
        l, t, r, b = self.box
        X = l + (x - self.x0) / (self.x1 - self.x0) * (r - l)
        Y = b - (y - self.y0) / (self.y1 - self.y0) * (b - t)
        return X * S, Y * S

    def axes(self, xticks=True):
        l, t, r, b = self.box
        d = self.d
        for v in nice_ticks(self.y0, self.y1):
            _, Y = self.px(self.x0, v)
            d.line([(l * S, Y), (r * S, Y)], fill=GRID, width=S)
            txt = _label(v)
            w = d.textlength(txt, font=self.f_small)
            d.text((l * S - w - 8 * S, Y - 8 * S), txt, fill=TEXT, font=self.f_small)
        for v in nice_ticks(self.x0, self.x1, 8):
            X, _ = self.px(v, self.y0)
            d.line([(X, t * S), (X, b * S)], fill=GRID, width=S)
            if xticks:
                txt = _label(v)
                w = d.textlength(txt, font=self.f_small)
                d.text((X - w / 2, b * S + 6 * S), txt, fill=TEXT, font=self.f_small)
        d.rectangle([l * S, t * S, r * S, b * S], outline=AXIS, width=S)
        d.text((l * S, 18 * S), self.title[:90], fill=TEXT, font=self.f_big)
        if xticks:
            w = d.textlength(self.xlabel, font=self.f_med)
            d.text(((l + r) / 2 * S - w / 2, (b + 26) * S), self.xlabel[:60], fill=TEXT, font=self.f_med)
        if self.ylabel:
            from PIL import Image, ImageDraw
            tw = int(d.textlength(self.ylabel[:60], font=self.f_med)) + 4 * S
            tmp = Image.new("RGB", (tw, 22 * S), BG)
            ImageDraw.Draw(tmp).text((0, 0), self.ylabel[:60], fill=TEXT, font=self.f_med)
            rot = tmp.rotate(90, expand=True)
            self.img.paste(rot, (8 * S, int(((t + b) / 2) * S - rot.height / 2)))

    def save(self, path: Path) -> Path:
        from PIL import Image
        path.parent.mkdir(parents=True, exist_ok=True)
        self.img.resize((W, H), Image.LANCZOS).save(path)
        return path


def _curve(c: _Canvas, f, color, width=3):
    l, t, r, b = c.box
    xs = np.linspace(c.x0, c.x1, 400)
    with np.errstate(all="ignore"):
        ys = np.asarray(f(xs), float)
    seg = []
    for x, y in zip(xs, ys):
        if math.isfinite(y) and c.y0 - (c.y1 - c.y0) <= y <= c.y1 + (c.y1 - c.y0):
            X, Y = c.px(x, min(max(y, c.y0), c.y1))
            seg.append((X, Y))
        elif seg:
            if len(seg) > 1:
                c.d.line(seg, fill=color, width=width * S, joint="curve")
            seg = []
    if len(seg) > 1:
        c.d.line(seg, fill=color, width=width * S, joint="curve")


def scatter(path: Path, x, y, *, yerr=None, fit=None, title="", xlabel="x", ylabel="y",
            highlight=(), legend: str = "", line: bool = False) -> Path:
    x, y = np.asarray(x, float), np.asarray(y, float)
    e = None if yerr is None else np.abs(np.asarray(yerr, float))
    has_res = fit is not None and x.size >= 3
    c = _Canvas(title, xlabel, ylabel, box=(100, 60, 930, 410 if has_res else 520))
    lo = y - (e if e is not None else 0)
    hi = y + (e if e is not None else 0)
    c.set_range(x, np.concatenate([lo, hi]))
    c.axes(xticks=not has_res)
    d = c.d
    ok = np.isfinite(x) & np.isfinite(y)
    if line and ok.sum() > 1:
        order = np.argsort(x[ok])
        d.line([c.px(a, b) for a, b in zip(x[ok][order], y[ok][order])], fill=ERR, width=2 * S)
    if e is not None:
        for xi, yi, ei in zip(x, y, e):
            if math.isfinite(xi) and math.isfinite(yi) and math.isfinite(ei):
                X, Y0 = c.px(xi, yi - ei)
                _, Y1 = c.px(xi, yi + ei)
                d.line([(X, Y0), (X, Y1)], fill=ERR, width=2 * S)
                d.line([(X - 4 * S, Y0), (X + 4 * S, Y0)], fill=ERR, width=2 * S)
                d.line([(X - 4 * S, Y1), (X + 4 * S, Y1)], fill=ERR, width=2 * S)
    if fit is not None:
        _curve(c, fit, FIT)
    hl = set(highlight)
    rad = 4 if x.size > 300 else 5
    for i, (xi, yi) in enumerate(zip(x, y)):
        if math.isfinite(xi) and math.isfinite(yi):
            X, Y = c.px(xi, yi)
            col = BAD if i in hl else DATA
            d.ellipse([X - rad * S, Y - rad * S, X + rad * S, Y + rad * S], fill=col)
    if legend:
        yy = 66
        for ln in legend.splitlines()[:6]:
            w = d.textlength(ln, font=c.f_small)
            d.text((920 * S - w, yy * S), ln, fill=FIT, font=c.f_small)
            yy += 18
    if has_res:
        with np.errstate(all="ignore"):
            res = y - np.asarray(fit(x), float)
        r = _Canvas("", xlabel, "residual", box=(100, 430, 930, 540))
        r.img, r.d = c.img, c.d
        r.set_range(np.array([c.x0, c.x1]), np.concatenate([res[np.isfinite(res)], [0.0]]), pad=0.12)
        r.x0, r.x1 = c.x0, c.x1
        l, t, rr, b = r.box
        for v in nice_ticks(r.y0, r.y1, 3):
            _, Y = r.px(r.x0, v)
            d.line([(l * S, Y), (rr * S, Y)], fill=GRID, width=S)
            txt = _label(v)
            w = d.textlength(txt, font=c.f_small)
            d.text((l * S - w - 8 * S, Y - 8 * S), txt, fill=TEXT, font=c.f_small)
        for v in nice_ticks(r.x0, r.x1, 8):
            X, _ = r.px(v, r.y0)
            d.line([(X, t * S), (X, b * S)], fill=GRID, width=S)
            txt = _label(v)
            w = d.textlength(txt, font=c.f_small)
            d.text((X - w / 2, b * S + 6 * S), txt, fill=TEXT, font=c.f_small)
        _, Y0 = r.px(r.x0, 0.0)
        d.line([(l * S, Y0), (rr * S, Y0)], fill=FIT, width=2 * S)
        for xi, ri in zip(x, res):
            if math.isfinite(xi) and math.isfinite(ri):
                X, Y = r.px(xi, ri)
                d.ellipse([X - 3 * S, Y - 3 * S, X + 3 * S, Y + 3 * S], fill=DATA)
        d.rectangle([l * S, t * S, rr * S, b * S], outline=AXIS, width=S)
        w = d.textlength(xlabel, font=c.f_med)
        d.text(((l + rr) / 2 * S - w / 2, (b + 26) * S), xlabel[:60], fill=TEXT, font=c.f_med)
    return c.save(path)


def histogram(path: Path, values, *, title="", xlabel="value", bins: int | None = None) -> Path:
    v = np.asarray(values, float)
    v = v[np.isfinite(v)]
    if bins is None:
        bins = int(min(60, max(5, round(math.sqrt(v.size))))) if v.size else 5
    counts, edges = np.histogram(v, bins=bins) if v.size else (np.zeros(5), np.linspace(0, 1, 6))
    c = _Canvas(title, xlabel, "count")
    c.set_range(edges, np.array([0.0, float(counts.max() if counts.size else 1)]), pad=0.04)
    c.y0 = 0.0
    c.axes()
    for n, a, b in zip(counts, edges[:-1], edges[1:]):
        if n:
            X0, Y0 = c.px(a, n)
            X1, Y1 = c.px(b, 0)
            c.d.rectangle([X0 + S, Y0, X1 - S, Y1], fill=ERR, outline=DATA, width=S)
    if v.size > 1:
        m, s = float(v.mean()), float(v.std(ddof=1))
        for xv, col in ((m, FIT), (m - s, AXIS), (m + s, AXIS)):
            if c.x0 <= xv <= c.x1:
                X, Yt = c.px(xv, c.y1)
                _, Yb = c.px(xv, 0)
                c.d.line([(X, Yt), (X, Yb)], fill=col, width=2 * S)
    return c.save(path)


PALETTE = [DATA, FIT, (160, 120, 255), (90, 230, 150), BAD, (240, 240, 240)]


def lines(path: Path, series, *, title="", xlabel="x", ylabel="y", equal: bool = False,
          marks=()) -> Path:
    """Line chart. `series` is a list of (x, y, label). `equal` keeps one unit the same
    length on both axes (orbits, trajectories). `marks` are (x, y, label) dots."""
    c = _Canvas(title, xlabel, ylabel)
    allx = np.concatenate([np.asarray(s[0], float) for s in series] + [np.array([m[0] for m in marks], float)])
    ally = np.concatenate([np.asarray(s[1], float) for s in series] + [np.array([m[1] for m in marks], float)])
    c.set_range(allx, ally)
    if equal:
        l, t, r, b = c.box
        sx, sy = (c.x1 - c.x0) / (r - l), (c.y1 - c.y0) / (b - t)
        s = max(sx, sy)
        cx, cy = (c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2
        c.x0, c.x1 = cx - s * (r - l) / 2, cx + s * (r - l) / 2
        c.y0, c.y1 = cy - s * (b - t) / 2, cy + s * (b - t) / 2
    c.axes()
    for i, (x, y, label) in enumerate(series):
        col = PALETTE[i % len(PALETTE)]
        x, y = np.asarray(x, float), np.asarray(y, float)
        step = max(1, x.size // 2000)
        pts = [c.px(a, b) for a, b in zip(x[::step], y[::step]) if math.isfinite(a) and math.isfinite(b)]
        if len(pts) > 1:
            c.d.line(pts, fill=col, width=3 * S, joint="curve")
        if label:
            w = c.d.textlength(label, font=c.f_small)
            c.d.text((920 * S - w, (66 + 18 * i) * S), label, fill=col, font=c.f_small)
    for x, y, label in marks:
        X, Y = c.px(x, y)
        c.d.ellipse([X - 5 * S, Y - 5 * S, X + 5 * S, Y + 5 * S], fill=FIT)
        if label:
            c.d.text((X + 8 * S, Y - 20 * S), label, fill=TEXT, font=c.f_small)
    return c.save(path)
