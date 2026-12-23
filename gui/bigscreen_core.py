"""gui/bigscreen_core.py: the living core of the big screen, an organism of light.

A few thousand particles (a shell, a nucleus, orbital streams and free dust) are posed with numpy, added up as
light in a small square buffer, given a glow, and turned to colour through a table. That one image is drawn scaled;
the thin instrument lines over it are ordinary QPainter strokes, so they stay sharp on any screen.

The real sound level is kept as a short history. It travels: listening, from the rim to the centre of the sphere;
speaking, from the centre outward, off the surface and into the dust. Nothing here pretends to hear anything.
"""
from __future__ import annotations

import math

import numpy as np
from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF

from gui.theme import C

STATES = ("idle", "listening", "thinking", "speaking", "muted", "sleeping", "offline")
TAU = 2 * math.pi

# How each state behaves; a cross-fade mixes the rows. Speeds are radians (or lives) per second.
#             idle  listen think speak muted sleep offline
_LOOK = {
    "shell":  (1.70, 1.45, 2.30, 1.75, 1.05, 0.55, 0.95),   # light of the surface
    "nucleus": (0.62, 0.62, 0.80, 0.80, 0.16, 0.55, 0.00),
    "orbit":  (0.80, 0.55, 0.95, 0.70, 0.14, 0.04, 0.08),
    "dust":   (0.12, 0.70, 0.22, 1.35, 0.00, 0.00, 0.00),
    "glow":   (0.55, 0.52, 0.72, 0.36, 0.42, 0.34, 0.14),
    "spin":   (0.16, 0.24, 0.50, 0.34, 0.025, 0.02, 0.00),
    "size":   (0.93, 0.90, 0.95, 0.96, 0.84, 0.74, 0.90),
    "breath": (0.022, 0.008, 0.01, 0.01, 0.006, 0.03, 0.00),
    "bands":  (0.00, 0.00, 1.00, 0.00, 0.00, 0.00, 0.00),   # how far the sphere has come apart into bands
    "wave":   (0.022, 0.015, 0.02, 0.05, 0.00, 0.012, 0.00),   # slow swell of the surface
    "patch":  (1.10, 0.55, 0.20, 0.80, 0.60, 1.00, 0.70),   # light and dark weather on the surface
    "ripple": (0.00, 1.00, 0.00, 0.55, 0.00, 0.00, 0.00),
    "spike":  (0.00, 0.10, 0.00, 1.00, 0.00, 0.00, 0.00),
    "course": (0.30, 0.32, 1.80, 0.80, 0.03, 0.04, 0.00),   # the tracers on their rings
    "inward": (0.00, 1.00, 0.00, 0.00, 0.00, 0.00, 0.00),
    "flow":   (0.05, -0.42, 0.25, 0.75, 0.00, 0.00, 0.00),   # dust: inward below zero, outward above
    "dial":   (0.62, 0.85, 0.85, 0.95, 0.55, 0.26, 0.50),
    "arcs":   (0.75, 0.85, 1.00, 0.95, 0.75, 0.26, 0.90),
    "turn":   (0.10, 0.16, 0.95, 0.28, 0.01, 0.01, 0.00),
    "meter":  (0.00, 1.00, 0.00, 1.00, 0.00, 0.00, 0.00),   # the dial shows the sound
    "broken": (0.00, 0.00, 0.00, 0.00, 0.00, 0.00, 1.00),
    "closed": (0.00, 0.00, 0.00, 0.00, 1.00, 0.00, 0.00),
}
_KEYS = tuple(_LOOK)
_TABLE = np.array([_LOOK[k] for k in _KEYS], np.float64)

# Calm states move so slowly that fewer frames look the same; step() says False in between.
_MIN_GAP = {"idle": 1 / 34, "muted": 1 / 20, "sleeping": 1 / 16}

_SIDE = (256, 400, 576)            # light buffer edge for quality 0, 1, 2
_SHARE = (0.32, 0.62, 1.0)         # share of the particles
_HALF = 1.5                        # the buffer covers this many r each way
_CELL = 8                          # glow is worked out on cells of this many buffer pixels
_NEAR = 3                          # a cell's glow reaches this many cells
_BANDS = 9
_RAYS = 84                         # tongues of the corona while speaking
_HZ, _HIST = 120, 128              # sound history: samples a second, samples kept
_AMAX = 5.0                        # light at the top of the colour table


def _rgb(c) -> np.ndarray:
    c = QColor(c)
    return np.array((c.redF(), c.greenF(), c.blueF()))


def _mix(a, b, t: float) -> np.ndarray:
    return a + (b - a) * t


def _finite(v, lo: float, hi: float) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return lo
    return min(hi, max(lo, v)) if math.isfinite(v) else lo


def _cut(k: np.ndarray) -> np.ndarray:
    return np.where(k > 1e-4, k, 0.0)


class _Light:
    """The buffers for one edge length, made once and reused every frame."""

    def __init__(self, side: int):
        n = side // _CELL
        self.side, self.n = side, n
        f32 = np.float32
        self.a = np.empty((side, side), f32)
        self.b = np.empty((side, side), f32)
        self.idx = np.empty((side, side), np.intp)
        self.ia = np.empty((side, side), np.int32)
        self.ib = np.empty((side, side), np.int32)
        self.pix = np.zeros((side, side), np.uint32)
        self.image = QImage(self.pix.data, side, side, side * 4, QImage.Format.Format_ARGB32_Premultiplied)
        self.glow = np.empty((side, side), f32)
        self.half = np.empty((n, side), f32)
        self.cells = np.empty((n, n), f32)
        self.cells_b = np.empty((n, n), f32)
        self.wide = np.empty((n, n), f32)
        self.tmp = np.empty((n, n), f32)
        # Kernel tails are cut to zero: left in, they become denormal numbers and the products take ten times as long.
        # A cell's pixels need only the cells within _NEAR of it: (first cell, end cell, weights) for each.
        fine = (np.arange(_CELL) + 0.5) / _CELL - 0.5
        self.up = []
        for i in range(n):
            first, end = max(0, i - _NEAR), min(n, i + _NEAR + 1)
            w = np.exp(-0.5 * ((fine[:, None] + i - np.arange(first, end)) / 0.80) ** 2)
            w = np.ascontiguousarray(w / w.sum(1, keepdims=True), f32)
            self.up.append((first, end, w, np.ascontiguousarray(w.T)))
        k = np.arange(n)
        g = _cut(np.exp(-0.5 * ((k[:, None] - k) / (n * 0.052)) ** 2))
        self.blur = (g / g.sum(1).max()).astype(f32)
        self.blur_t = np.ascontiguousarray(self.blur.T)
        lo, hi = n // 4, n - n // 4
        self.mid, self.mid_fine = (lo, hi), slice(lo * _CELL, hi * _CELL)
        d = np.hypot(*np.meshgrid(*[(k + 0.5) / n * 2 * _HALF - _HALF] * 2))
        self.dist = d.astype(f32)
        # The glow must reach zero before the buffer's edge, or the square would show.
        self.window = np.clip((_HALF * 0.985 - d) / 0.34, 0, 1).astype(f32) ** 2
        self.mid_window = np.clip((_HALF * 0.42 - d) / 0.35, 0, 1).astype(f32) ** 2
        self.halo = _cut(np.exp(-(d / 0.62) ** 2)).astype(f32)
        self.heart = _cut(np.exp(-(d / 0.20) ** 2)).astype(f32)
        # A still, tiny grain hides the steps of the 8-bit table in the dark glow.
        self.grain = np.random.default_rng(5).random((side, side), f32)

    def spread(self, cells: np.ndarray, lo: int, hi: int) -> None:
        """The cells lo..hi (each way) smoothly enlarged into `glow`.

        In many small products on purpose. numpy hands a large one (over about 260,000 multiplications) to every
        processor core, and its waiting threads kept three of them busy all day for this one picture."""
        top, bottom = max(0, lo - _NEAR), min(self.n, hi + _NEAR)
        for i in range(lo, hi):
            first, end, _w, across = self.up[i]
            np.matmul(cells[top:bottom, first:end], across, out=self.half[top:bottom, i * _CELL:(i + 1) * _CELL])
        x = slice(lo * _CELL, hi * _CELL)
        for i in range(lo, hi):
            first, end, down, _w = self.up[i]
            np.matmul(down, self.half[first:end, x], out=self.glow[i * _CELL:(i + 1) * _CELL, x])


class LivingCore:
    EXTENT = 1.62

    def __init__(self, reduced: bool = False):
        self.reduced = bool(reduced)
        self.quality = 2
        self._w = np.zeros(len(STATES))
        self._w[0] = 1.0
        self._v = dict(zip(_KEYS, (_TABLE @ self._w).tolist()))
        self._state = "idle"
        self._share = _SHARE[2]
        self._gap = 0.0
        self._env = self._slow = 0.0
        self._hist = np.zeros(_HIST, np.float64)
        self._hist_t = 0.0
        self._ph = dict.fromkeys(("spin", "breath", "s1", "s2", "s3", "s4", "rip", "orbit", "nuc", "dial", "arc", "arc2",
                                  "bezel", "sway"), 0.0)
        self._ph.update(s2=1.3, s3=2.1, s4=4.0, arc=0.6, arc2=2.2)
        self._band = np.zeros(_BANDS)
        self._flow = 0.0
        self._shocks: list[float] = []
        self._pulses: list[list[float]] = []
        self._palette: tuple = ()
        self._lut_key = self._mix_key = None
        self._paths: tuple = (0.0, [])
        self._lut = np.zeros(256 * 32, np.uint32)
        self._light: _Light | None = None
        self._seed()

    # ---- the particles -------------------------------------------------------------------------------------------
    def _seed(self) -> None:
        rng = np.random.default_rng(57)
        f = np.float32
        n = 5600
        i = (np.arange(n) + 0.5)[rng.permutation(n)]           # shuffled: any first part is an even, thinner sphere
        y = 1 - 2 * i / n
        lon = (i * math.pi * (3 - math.sqrt(5))) % TAU
        k = np.minimum(((y + 1) / 2 * _BANDS).astype(int), _BANDS - 1)
        self._sh_y, self._sh_lon, self._sh_k = y.astype(f), lon.astype(f), k
        self._sh_mid = ((k + 0.5) / _BANDS * 2 - 1).astype(f)
        self._sh_u = (rng.random(n) ** 1.6).astype(f)
        self._sh_b = np.where(rng.random(n) < 0.07, 1.0, 0.0).astype(f)
        self._band_dir = np.where(np.arange(_BANDS) % 2, -1.0, 1.0) * (0.75 + 0.5 * rng.random(_BANDS))
        self._band_r = (np.where(np.arange(_BANDS) % 2, 0.13, -0.05) + 0.03 * rng.random(_BANDS)).astype(f)
        self._band_tilt = (0.20 * np.where(np.arange(_BANDS) % 2, -1.0, 1.0)).astype(f)

        n = 1100
        v = rng.normal(size=(3, n))
        v /= np.linalg.norm(v, axis=0)
        self._nu_v = v.astype(f)
        self._nu_r = (rng.random(n) ** 0.75).astype(f)
        self._nu_s = (rng.random(n) * TAU).astype(f)

        n = 1500
        ring = np.arange(n) % 3
        self._or_ring = ring
        s = rng.random(n) ** 1.7                                # bunched behind each tracer, thinning into a tail
        self._or_a = (-s * TAU * 0.92).astype(f)
        self._or_w = ((1 - s) ** 1.6 + 0.10).astype(f)
        self._or_r = rng.normal(0, 0.012, n).astype(f) * (1 + 2.0 * s).astype(f)
        self._or_h = rng.normal(0, 0.012, n).astype(f) * (1 + 2.0 * s).astype(f)
        self._rings = ((1.24, 0.42, -0.42, 1.0), (1.33, 1.22, 0.62, -0.72), (1.16, -0.95, 0.30, 0.86))
        self._ring_m = []
        for _r, tx, tz, _sp in self._rings:
            cx, sx, cz, sz = math.cos(tx), math.sin(tx), math.cos(tz), math.sin(tz)
            self._ring_m.append(np.array([[cz, -sz * cx], [sz, cz * cx], [0.0, sx]], f))   # columns: ring x and ring z
        self._ring_x = np.stack([m[:, 0] for m in self._ring_m], 1)
        self._ring_z = np.stack([m[:, 1] for m in self._ring_m], 1)
        self._ring_n = np.cross(self._ring_x.T, self._ring_z.T).T.astype(f)
        self._ring_r = np.array([r[0] for r in self._rings], f)
        self._ring_sp = np.array([r[3] for r in self._rings], f)

        n = 2600
        self._du_a = (rng.random(n) * TAU).astype(f)
        self._du_ray = np.round(self._du_a / TAU * _RAYS).astype(int) % _RAYS
        # From a dust mote's own angle to its ray's, keeping a little width that opens outward.
        self._du_to = ((self._du_ray * (TAU / _RAYS) - self._du_a + math.pi) % TAU - math.pi).astype(f)
        self._du_t = rng.random(n).astype(f)
        self._du_z = rng.uniform(-0.8, 0.8, n).astype(f)
        self._du_w = (0.25 + 0.75 * rng.random(n) ** 2).astype(f)

        total = 5600 + 1100 + 1500 + n
        self._x, self._y = np.empty(total, f), np.empty(total, f)
        self._wa, self._wb = np.empty(total, f), np.empty(total, f)
        self._bin = np.empty((4, total), np.intp)
        self._bw = np.empty((4, total), np.float64)

    # ---- time ----------------------------------------------------------------------------------------------------
    def step(self, dt: float, state: str, level: float) -> bool:
        dt = _finite(dt, 0.0, 0.1)                              # after a stall, carry on instead of leaping
        level = _finite(level, 0.0, 1.0)
        state = state if state in STATES else "idle"
        changed = state != self._state
        self._state = state

        goal = STATES.index(state)
        ease = 1 - math.exp(-dt / 0.26)
        if self._w[goal] < 1.0:
            changed = True
            self._w *= 1 - ease
            self._w[goal] += ease
            if self._w[goal] > 0.997:
                self._w[:] = 0.0
                self._w[goal] = 1.0
            self._v = dict(zip(_KEYS, (_TABLE @ self._w).tolist()))
        v = self._v

        want = _SHARE[min(2, max(0, int(self.quality)))]
        if self._share != want:
            changed = True
            self._share += (want - self._share) * (1 - math.exp(-dt / 0.35))
            if abs(self._share - want) < 0.004:
                self._share = want

        palette = (C.PRI, C.WHITE, C.GREEN, C.ACC, C.ACC2, C.MUTED_C, C.TEXT_DIM)
        if palette != self._palette:
            self._palette, changed = palette, True

        if self.reduced:
            # A fixed, invented level: the shape of the state without anything moving.
            self._pulses.clear()
            self._shocks.clear()
            if np.abs(self._hist - 0.4).max() > 0.004:
                self._hist += (0.4 - self._hist) * ease
                changed = True
            self._env = float(self._hist[0])
            return changed

        self._sound(dt, level)
        ph = self._ph
        e = self._env
        alive = 1 - v["broken"]                                 # offline, everything stops
        for name, speed in (
                ("spin", v["spin"]), ("breath", 1.15), ("s1", 0.5 + 2.4 * v["spike"]), ("s2", 0.37 + 1.7 * v["spike"]),
                ("s3", 0.43 + 2.9 * v["spike"]), ("s4", 0.29 + 2.1 * v["spike"]), ("sway", 0.21),
                ("rip", 9.0 * (2 * v["inward"] - 1)),
                ("orbit", v["course"]),
                ("nuc", 0.5 + 2.2 * v["bands"] + 2.0 * e * v["meter"]),
                ("dial", 0.02), ("arc", v["turn"]), ("bezel", 0.35 * v["turn"]), ("arc2", -0.7 * v["turn"])):
            ph[name] = (ph[name] + speed * alive * dt) % TAU
        self._band = (self._band + self._band_dir * (1.9 * v["bands"] * dt)) % TAU
        self._flow = (self._flow + v["flow"] * (0.55 + 0.9 * e) * dt) % 1.0
        self._shocks = [t + dt / 0.75 for t in self._shocks if t + dt / 0.75 < 1]
        for q in self._pulses:
            q[1] += dt / 0.9
        self._pulses = [q for q in self._pulses if q[1] < 1]

        if self._w[-1] == 1.0 and not (changed or self._pulses or self._shocks):
            return False
        self._gap += dt
        busy = changed or self._pulses or self._shocks or float(self._w.max()) < 1.0
        if busy or self._gap >= _MIN_GAP.get(state, 0.0) - 1e-4:
            self._gap = 0.0
            return True
        return False

    def _sound(self, dt: float, level: float) -> None:
        old = self._env
        tau = 0.025 if level > old else 0.13
        self._env = old + (level - old) * (1 - math.exp(-dt / tau))
        self._slow += (self._env - self._slow) * (1 - math.exp(-dt / 0.45))
        self._hist_t += dt * _HZ
        n = min(int(self._hist_t), _HIST)
        self._hist_t -= int(self._hist_t)
        if n:
            self._hist[n:] = self._hist[:_HIST - n].copy()
            self._hist[:n] = np.linspace(self._env, old, n, endpoint=False)
        loud = self._v["spike"] > 0.6 and self._env > 0.5 and self._env - self._slow > 0.16
        if loud and (not self._shocks or min(self._shocks) > 0.32) and len(self._shocks) < 3:
            self._shocks.append(0.0)

    def pulse(self, angle: float) -> None:
        if not self.reduced and len(self._pulses) < 6:
            try:
                angle = float(angle)
            except (TypeError, ValueError):
                return
            if math.isfinite(angle):
                self._pulses.append([angle % TAU, 0.0])

    def _heard(self, age) -> np.ndarray:
        """The level `age` seconds ago, for each entry of `age`."""
        return np.interp(age * _HZ + self._hist_t, _TICKS, self._hist).astype(np.float32)

    # ---- pose ----------------------------------------------------------------------------------------------------
    def _pose(self) -> int:
        v, ph, share = self._v, self._ph, self._share
        size = v["size"] * (1 + v["breath"] * math.sin(ph["breath"]) * (not self.reduced))
        gain = share ** -0.88                                   # fewer particles carry the same light
        t = v["bands"]
        at = 0

        # The shell.
        n = int(len(self._sh_y) * share)
        k = self._sh_k[:n]
        mid = self._sh_mid[:n]
        y = mid + (self._sh_y[:n] - mid) * (1 - 0.50 * t)
        lon = self._sh_lon[:n] + (self._band[k] + ph["spin"]).astype(np.float32)
        c = np.sqrt(np.maximum(0, 1 - y * y))
        x, z = c * np.cos(lon), c * np.sin(lon)
        s = (np.sin(4 * x + ph["s1"] + 1.7 * np.sin(2 * y + ph["s2"])) + np.sin(5 * y - ph["s3"] + 2 * z)
             + np.sin(4 * z + ph["s4"] + 2 * x)) * 0.3333
        patch = np.clip(0.5 + 0.95 * s, 0.04, 1.4)
        light = 1 + (patch - 0.62) * v["patch"]
        if t > 0.002:
            # Each band carries a comet: a bright head and a long tail along its direction of travel.
            tail = (self._sh_lon[:n] * _BAND_SIGN[k] % 2.0944) / 2.0944
            light *= 1 + t * (2.1 * tail ** 3 - 0.48)
            tilt = self._band_tilt[k] * t
            ct, st = np.cos(tilt), np.sin(tilt)
            y, z = y * ct - z * st, y * st + z * ct
        # The body leans toward the viewer and sways a little.
        lean, roll = 0.36 + 0.07 * math.sin(ph["sway"]), 0.22 * math.cos(ph["sway"]) - 0.30 * t
        cl, sl, cr, sr = math.cos(lean), math.sin(lean), math.cos(roll), math.sin(roll)
        y, z = y * cl - z * sl, y * sl + z * cl
        x, y = x * cr - y * sr, x * sr + y * cr
        rad = 1 + v["wave"] * s + t * self._band_r[k]
        sound = max(v["ripple"], v["spike"])
        if sound > 0.002:
            front = np.arccos(np.clip(z, -1, 1)) * (2 / math.pi)     # 0 facing the viewer, 1 at the rim, 2 behind
            inn = v["inward"]
            age = (np.abs(1 - front) * inn + front * (1 - inn)) * 0.34
            a = self._heard(age)
            ring = 0.5 + 0.5 * np.sin(front * 21 + ph["rip"])
            light *= 1 + v["ripple"] * a * (4.6 * ring ** 3 - 0.85)
            rad += v["ripple"] * a * (ring - 0.4) * 0.09
            # Tongues of light: a second, finer pattern on the swell decides where the surface leaps.
            fine = np.sin(9 * x + ph["s4"]) * np.sin(8 * y - ph["s2"]) * np.sin(9 * z + ph["s1"])
            lobe = np.maximum(0, 0.35 * s + fine) ** 1.3 * 0.95
            thorn = np.minimum(v["spike"] * a * lobe, 0.48)
            rad += thorn * (0.25 + 0.75 * self._sh_u[:n])
            light *= 1 + 3.2 * thorn - 0.25 * v["spike"]
        persp = size * rad / (1 - 0.17 * z)
        depth = 0.13 + 0.87 * np.clip(0.5 + 0.5 * z, 0, 1) ** 1.7
        light *= depth * (gain * 0.98 * v["shell"])
        m = slice(at, at + n)
        self._x[m], self._y[m] = x * persp, y * persp
        tint = self._sh_b[:n]
        self._wa[m], self._wb[m] = light * (1 - tint), light * tint * 1.6
        at += n

        # The nucleus: a small hot swarm that swells with the sound.
        if v["nucleus"] > 0.004:
            n = int(len(self._nu_r) * share)
            e = self._env * v["meter"]
            rr = self._nu_r[:n] * (0.27 + 0.13 * e + 0.05 * t) * size * (
                1 + 0.22 * np.sin(self._nu_s[:n] + ph["breath"] + 3 * self._nu_r[:n]))
            ang = ph["nuc"]
            ca, sa = math.cos(ang), math.sin(ang)
            vx, vy, vz = self._nu_v[:, :n]
            m = slice(at, at + n)
            self._x[m] = (vx * ca - vz * sa) * rr
            self._y[m] = (vy * 0.94 + (vx * sa + vz * ca) * 0.34) * rr
            w = (0.34 + 0.5 * e) * gain * v["nucleus"] * (1.2 - self._nu_r[:n])
            self._wa[m], self._wb[m] = 0.35 * w, w
            at += n

        # Orbital streams, each a comet on a tilted ring.
        if v["orbit"] > 0.004:
            n = int(len(self._or_a) * share)
            g = self._or_ring[:n]
            a = self._or_a[:n] * np.sign(self._ring_sp)[g] + self._orbit_angles()[g]
            rr = self._ring_r[g] + self._or_r[:n]
            ca, sa = np.cos(a) * rr, np.sin(a) * rr
            h = self._or_h[:n]
            xx, zz, nn = self._ring_x[:, g], self._ring_z[:, g], self._ring_n[:, g]
            z = xx[2] * ca + zz[2] * sa
            pz = 1 / (1 - 0.10 * z)
            m = slice(at, at + n)
            self._x[m] = (xx[0] * ca + zz[0] * sa + nn[0] * h) * pz
            self._y[m] = (xx[1] * ca + zz[1] * sa + nn[1] * h) * pz
            w = self._or_w[:n] * (0.25 + 0.75 * np.clip(0.5 + 0.45 * z, 0, 1)) * (gain * v["orbit"])
            self._wa[m], self._wb[m] = 0.15 * w, w
            at += n

        # Dust: drawn in while listening, thrown out while speaking.
        if v["dust"] > 0.004:
            n = int(len(self._du_a) * share)
            u = (self._du_t[:n] + self._flow) % 1.0
            inn, out = v["inward"], v["spike"]
            a = self._du_a[:n] + (1 - u) * 0.75 * inn + ph["spin"]
            rr = size * 0.97 + (1.42 - size * 0.97) * u
            flat = np.sqrt(1 - (self._du_z[:n] * (1 - u) * 0.55) ** 2)
            w = np.sin(math.pi * u) * self._du_w[:n] * (gain * v["dust"])
            if inn > 0.002:
                w *= 1 + inn * (1.3 * self._env - 0.35)
            if out > 0.002:
                # Speaking, the dust stands in rays: a corona whose tongues are as long as the voice was loud.
                h = self._heard(0.12 + 0.22 * u)
                ray = size * 0.99 + u * (0.05 + 0.66 * h * self._tongues()[self._du_ray[:n]])
                rr += (np.minimum(ray, 1.44) - rr) * out
                a += (self._du_a[:n] - a + self._du_to[:n] * (0.97 - 0.12 * u)) * out
                flat += (1 - flat) * out
                w *= 1 + out * ((1.25 - u) * (0.35 + 3.0 * h) - 1)
            m = slice(at, at + n)
            self._x[m], self._y[m] = np.cos(a) * rr * flat, np.sin(a) * rr * flat
            self._wa[m], self._wb[m] = w * 0.9, w * 0.35
            at += n

        for t in self._shocks:
            # A loud moment runs outward as a front of light through whatever is there.
            d = np.sqrt(self._x[:at] ** 2 + self._y[:at] ** 2)
            front = np.exp(-((d - 0.55 - 0.85 * t) / 0.07) ** 2) * (3.2 * (1 - t))
            self._wa[:at] *= 1 + front
        for angle, age in self._pulses:
            # A panel's beam lights the particles in its way.
            px, py = self._x[:at], self._y[:at]
            along = px * math.cos(angle) + py * math.sin(angle)
            across = px * -math.sin(angle) + py * math.cos(angle)
            lit = np.exp(-((along - 1.5 * age) / 0.22) ** 2 - (across / 0.20) ** 2) * (3.0 * (1 - age))
            self._wa[:at] *= 1 + lit
        return at

    def _tongues(self) -> np.ndarray:
        """How far each ray of the corona reaches, 0..1; a few lead and the rest follow."""
        ph = self._ph
        wave = np.sin(3 * _RAY_A + ph["s1"]) * np.sin(4 * _RAY_A - ph["s3"])
        return (0.22 + 0.78 * np.abs(0.55 * wave + 0.45 * np.sin(17 * _RAY_A + ph["s2"]) * np.sin(23 * _RAY_A - ph["s4"]))
                ** 0.8).astype(np.float32)

    def _orbit_angles(self) -> np.ndarray:
        # Whole multiples of one phase would jump when it wraps, so each ring has its own way round.
        p = self._ph["orbit"]
        return np.array((p, 2.0 - p, 4.1 + p), np.float32)

    # ---- light ---------------------------------------------------------------------------------------------------
    def _expose(self, side: int) -> _Light:
        L = self._light
        if L is None or L.side != side:
            L = self._light = _Light(side)
        n = self._pose()
        v = self._v
        scale = side / (2 * _HALF)
        lim = _HALF * 0.985
        x, y = self._x[:n], self._y[:n]
        np.clip(x, -lim, lim, out=x)
        np.clip(y, -lim, lim, out=y)
        a, b = self._wa[:n], self._wb[:n]
        edge = np.clip((_HALF * 0.98 - np.sqrt(x * x + y * y)) * 8, 0, 1)
        a *= edge
        b *= edge
        density = (side / 576) ** 1.2 * 1.25
        self._splat(x, y, (a * density, b * density), scale, side, (L.a, L.b))

        # Glow from the same particles, on a grid so coarse that the blur is nearly free.
        n1, e = L.n, self._env * v["meter"]
        per = 0.052 * (n1 / 72) ** 2
        self._splat(x, y, (a * per, b * per), n1 / (2 * _HALF), n1, (L.cells, L.cells_b))
        glow = np.float32(v["glow"])
        L.cells += 0.6 * L.cells_b
        self._soften(L, L.cells, np.float32(1.0 + 0.7 * e) * glow)
        L.cells += L.halo * np.float32(0.050 * glow)
        L.cells *= L.window
        L.spread(L.cells, 0, L.n)
        L.a += L.glow
        if v["nucleus"] > 0.004:
            # The heart's own glow stays near the centre, so only the middle quarter of the buffer is worked out.
            self._soften(L, L.cells_b, np.float32(1.0 + 0.7 * e) * glow)
            L.cells_b += L.heart * np.float32((0.30 + 0.45 * e) * v["nucleus"])
            L.cells_b *= L.mid_window
            L.spread(L.cells_b, *L.mid)
            fine = L.mid_fine
            L.b[fine, fine] += L.glow[fine, fine]

        # Square-root coding spends the table's steps on the dark end, where the eye sees them.
        for buf, steps, idx in ((L.a, 255, L.ia), (L.b, 31, L.ib)):
            buf *= steps * steps / _AMAX
            np.sqrt(buf, out=buf)
            buf += L.grain
            np.minimum(buf, steps, out=buf)
            np.copyto(idx, buf, casting="unsafe")
        np.left_shift(L.ia, 5, out=L.ia)
        np.bitwise_or(L.ia, L.ib, out=L.ia)
        np.copyto(L.idx, L.ia)
        np.take(self._lut, L.idx, out=L.pix, mode="clip")
        return L

    @staticmethod
    def _soften(L: _Light, cells: np.ndarray, wide) -> None:
        """Near glow plus a wide one, in place."""
        cut = L.n // 2
        for part in (slice(0, cut), slice(cut, L.n)):
            np.matmul(L.blur[part], cells, out=L.tmp[part])
        for part in (slice(0, cut), slice(cut, L.n)):
            np.matmul(L.tmp[part], L.blur_t, out=L.wide[part])
        L.wide *= wide
        cells *= 0.55
        cells += L.wide

    def _splat(self, x, y, lights, scale: float, side: int, outs) -> None:
        """Adds each particle's light to the four pixels it lies between, once for each of the two colours."""
        n = len(x)
        fx, fy = (x + _HALF) * scale - 0.5, (y + _HALF) * scale - 0.5
        ix, iy = np.floor(fx), np.floor(fy)
        fx -= ix
        fy -= iy
        np.clip(ix, 0, side - 2, out=ix)
        np.clip(iy, 0, side - 2, out=iy)
        bins, bw = self._bin.reshape(-1)[:4 * n].reshape(4, n), self._bw.reshape(-1)[:4 * n].reshape(4, n)
        first = bins[0]
        np.copyto(first, iy * side + ix, casting="unsafe")
        for i, off in enumerate((1, side, side + 1), 1):
            np.add(first, off, out=bins[i])
        gx, gy = 1 - fx, 1 - fy
        corners = (gx * gy, fx * gy, gx * fy, fx * fy)
        for w, out in zip(lights, outs):
            for i in range(4):
                np.multiply(corners[i], w, out=bw[i])
            light = np.bincount(bins.reshape(-1), bw.reshape(-1), side * side)
            np.copyto(out, light.reshape(side, side), casting="same_kind")

    # ---- colour --------------------------------------------------------------------------------------------------
    def _colours(self):
        """Body, heart, lines and highlight for now's mix of states; worked out again only when mix or theme changes."""
        key = (C.PRI, C.WHITE, C.GREEN, C.ACC, C.ACC2, C.MUTED_C, C.TEXT_DIM, *self._w.tolist())
        if key != self._mix_key:
            self._mix_key, self._mixed = key, self._mix_colours()
        return self._mixed

    def _mix_colours(self):
        pri, white, green = _rgb(C.PRI), _rgb(C.WHITE), _rgb(C.GREEN)
        amber, red = _mix(_rgb(C.ACC2), _rgb(C.ACC), 0.55), _rgb(C.MUTED_C)
        grey = np.full(3, _rgb(C.TEXT_DIM).mean() * 1.15)
        ember = _mix(_rgb(C.ACC), red, 0.12)
        #            body                    heart and streams            lines                highlight
        rows = ((pri, _mix(pri, white, 0.35), pri, amber),
                (green, _mix(green, white, 0.30), green, white),
                (amber, _mix(amber, white, 0.30), amber, pri),
                (_mix(pri, white, 0.12), _mix(pri, white, 0.50), _mix(pri, white, 0.30), amber),
                (red * 0.85, red * 0.8, red, red),
                (ember, ember, ember, ember),
                (grey, grey, grey, grey))
        w = self._w
        return [sum(w[i] * rows[i][j] for i in range(len(rows)) if w[i] > 0) for j in range(4)]

    def _tint(self, body, heart) -> None:
        key = (tuple(np.round(body, 3)), tuple(np.round(heart, 3)))
        if key == self._lut_key:
            return
        self._lut_key = key
        a = (np.arange(256) / 255.0)[:, None, None] ** 2 * _AMAX
        b = (np.arange(32) / 31.0)[None, :, None] ** 2 * _AMAX
        total = a + b
        hue = (a * body + b * heart) / np.maximum(total, 1e-6)
        # The hue holds as the light rises; past full it burns out to white, as a real highlight does.
        level, burn = 1 - np.exp(-1.7 * total), 1 - np.exp(-0.42 * np.maximum(0, total - 0.8))
        rgb = hue * level
        rgb += (1 - rgb) * burn
        rgb[0, 0] = 0
        c = (rgb * 255 + 0.5).astype(np.uint32)
        alpha = c.max(axis=2)
        self._lut[:] = ((alpha << 24) | (c[..., 0] << 16) | (c[..., 1] << 8) | c[..., 2]).reshape(-1)

    # ---- paint ---------------------------------------------------------------------------------------------------
    def paint(self, p: QPainter, cx: float, cy: float, r: float) -> None:
        if not (math.isfinite(cx) and math.isfinite(cy) and math.isfinite(r)) or r < 4:
            return
        body, heart, line, spark = self._colours()
        self._tint(body, heart)
        q = min(2, max(0, int(self.quality)))
        dpr = p.device().devicePixelRatioF() if p.device() is not None else 1.0
        # Never more pixels than the screen will show; whole steps, so a resize does not rebuild every frame.
        fit = int(math.ceil(2 * _HALF * r * dpr / 80)) * 80
        L = self._expose(max(160, min(_SIDE[q], fit)))

        p.save()
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.translate(cx, cy)
            self._rings_paint(p, r, line, spark, front=False)
            p.drawImage(QRectF(-_HALF * r, -_HALF * r, 2 * _HALF * r, 2 * _HALF * r), L.image)
            self._rings_paint(p, r, line, spark, front=True)
            self._dial_paint(p, r, line, spark)
            self._events_paint(p, r, line, spark)
        finally:
            p.restore()

    @staticmethod
    def _pen(rgb, alpha: float, width: float) -> QPen:
        c = QColor.fromRgbF(*(min(1.0, max(0.0, float(x))) for x in rgb), min(1.0, max(0.0, alpha)))
        pen = QPen(c, width)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        return pen

    def _ring_paths(self, r: float) -> list:
        """Each ring as its far and near half; they only change with the size."""
        if self._paths[0] != r:
            out = []
            for m, (rr, *_rest) in zip(self._ring_m, self._rings):
                pair = []
                for front in (False, True):
                    # z = sin(a) * m[2][1], so each half is one half-turn.
                    a = (0.0 if (m[2, 1] > 0) == front else math.pi) + _HALF_TURN
                    ca, sa = np.cos(a) * rr, np.sin(a) * rr
                    pz = r / (1 - 0.10 * (m[2, 1] * sa))
                    xs, ys = (m[0, 0] * ca + m[0, 1] * sa) * pz, (m[1, 0] * ca + m[1, 1] * sa) * pz
                    pair.append(QPolygonF([QPointF(x, y) for x, y in zip(xs.tolist(), ys.tolist())]))
                out.append(pair)
            self._paths = (r, out)
        return self._paths[1]

    def _rings_paint(self, p, r, line, spark, front: bool) -> None:
        """The paths of the streams: the near half over the sphere, the far half fainter and behind it."""
        strength = self._v["orbit"]
        if strength < 0.02:
            return
        heads = self._orbit_angles()
        for i, (rr, *_rest) in enumerate(self._rings):
            m = self._ring_m[i]
            p.setPen(self._pen(line, (0.40 if front else 0.15) * strength, 1.0))
            p.drawPolyline(self._ring_paths(r)[i][front])
            h = float(heads[i])
            hz = m[2, 1] * math.sin(h)
            if (hz >= 0) == front:
                pz = r * rr / (1 - 0.10 * rr * hz)
                at = QPointF(float(m[0, 0] * math.cos(h) + m[0, 1] * math.sin(h)) * pz,
                             float(m[1, 0] * math.cos(h) + m[1, 1] * math.sin(h)) * pz)
                near = 0.55 + 0.45 * hz
                p.setPen(Qt.PenStyle.NoPen)
                col = QColor.fromRgbF(*np.clip(spark, 0, 1).tolist(), min(1.0, 1.5 * strength) * 0.28 * near)
                p.setBrush(col)
                p.drawEllipse(at, r * 0.022, r * 0.022)
                col.setAlphaF(min(1.0, 1.6 * strength * near))
                p.setBrush(col)
                p.drawEllipse(at, r * 0.0095, r * 0.0095)
                p.setBrush(Qt.BrushStyle.NoBrush)

    @staticmethod
    def _arc(p, rad: float, start: float, span: float) -> None:
        # Qt draws a one-pixel arc some fifty times faster than a wide one, so a wide one is a few side by side.
        pen = p.pen()
        wide = pen.widthF()
        n = max(1, math.ceil(wide - 0.05))
        pen.setWidthF(1.0)
        p.setPen(pen)
        a, b = round(-math.degrees(start) * 16), round(-math.degrees(span) * 16)
        for i in range(n):
            q = rad + ((i / (n - 1) - 0.5) * (wide - 1) if n > 1 else 0.0)
            p.drawArc(QRectF(-q, -q, 2 * q, 2 * q), a, b)
        pen.setWidthF(wide)
        p.setPen(pen)

    def _dial_paint(self, p, r, line, spark) -> None:
        v, ph = self._v, self._ph
        thin = max(1.0, r / 300)
        dial, meter, broken = v["dial"], v["meter"], v["broken"]
        # 120 ticks; while there is sound they are its trace, newest at the bottom and running up both sides.
        ang = _TICK_A + ph["dial"]
        off = np.abs((_TICK_A - math.pi / 2 + math.pi) % TAU - math.pi) / math.pi
        h = self._heard(off * 0.85) * meter
        reach = 1.545 - 0.012 - 0.018 * _TICK_MAJOR - 0.085 * h * (1 - 0.35 * off)
        ca, sa = np.cos(ang) * r, np.sin(ang) * r
        outer = 1.545 + 0.02 * _TICK_MAJOR
        x1, y1, x2, y2 = (k.tolist() for k in (ca * reach, sa * reach, ca * outer, sa * outer))
        keep = (_TICK_GAP > broken * 0.62).tolist()
        major = _TICK_MAJOR.tolist()
        hot = (h > 0.16).tolist()
        sets = ([], [], [])
        for i in range(len(x1)):
            if keep[i]:
                sets[2 if hot[i] else 1 if major[i] else 0].append(QLineF(x1[i], y1[i], x2[i], y2[i]))
        for lines, alpha, width in ((sets[0], 0.42, thin), (sets[1], 0.95, thin * 1.25), (sets[2], 1.0, thin * 1.9)):
            if lines:
                p.setPen(self._pen(line, alpha * dial, width))
                p.drawLines(lines)

        arcs = v["arcs"]
        whole = 1 - broken
        if arcs < 0.01:
            return
        a, b = ph["arc"], ph["arc2"]
        rad = 1.455 * r
        closed = v["closed"]
        # The bezel: three segments that move apart when offline and close into one ring when muted.
        gap = 0.10 + 0.50 * broken - 0.10 * closed
        droop = 0.16 * broken
        p.setPen(self._pen(line, (0.34 + 0.26 * closed + 0.30 * broken) * arcs, thin * (1 + 0.8 * (closed + broken))))
        for i in range(3):
            self._arc(p, rad - i * droop * 0.45 * r * 0.5, ph["bezel"] + i * TAU / 3 + gap / 2 + droop * i,
                      TAU / 3 - gap - 0.25 * broken * (i == 1))
        if whole > 0.02:
            p.setPen(self._pen(line, 0.85 * arcs * whole, thin * 2.6))
            self._arc(p, 1.425 * r, a, 0.62)
            self._arc(p, 1.425 * r, a + math.pi, 0.30)
            p.setPen(self._pen(line, 0.45 * arcs * whole, thin * 1.4))
            self._arc(p, 1.395 * r, b, 1.15)
            self._arc(p, 1.395 * r, b + 2.5, 0.55)
            p.setPen(self._pen(spark, 0.95 * arcs * whole, thin * 2.6))
            self._arc(p, 1.425 * r, a + 0.72, 0.16)
            self._arc(p, 1.395 * r, b + 1.22, 0.07)

    def _events_paint(self, p, r, line, spark) -> None:
        thin = max(1.0, r / 300)
        voice = self._v["spike"] * float(self._heard(0.2))
        fine = (self._share - _SHARE[0]) / (1 - _SHARE[0])      # long slanted lines are dear, so they fade out at quality 0
        if voice * fine > 0.02:
            # A hair of light along every other ray keeps the corona crisp where the particles are soft.
            size = self._v["size"]
            root, ca, sa = size * 1.04 * r, np.cos(_RAY_A[::2]), np.sin(_RAY_A[::2])
            tip = np.minimum(size * 1.04 + 0.58 * voice * self._tongues()[::2], 1.42) * r
            p.setPen(self._pen(line, 0.42 * fine * min(1.0, 0.4 + voice), 1.0))
            p.drawLines([QLineF(*q) for q in zip((ca * root).tolist(), (sa * root).tolist(),
                                                 (ca * tip).tolist(), (sa * tip).tolist())])
        for angle, t in self._pulses:
            go = 1 - (1 - t) ** 2
            fade = math.sin(math.pi * min(1.0, 0.12 + t * 0.88))
            head = 0.95 + 0.60 * go
            for k, wide in ((0.0, 0.30), (0.10, 0.20), (0.18, 0.11)):
                p.setPen(self._pen(spark if not k else line, (0.95 - 3 * k) * fade, thin * (2.6 - 6 * k)))
                self._arc(p, max(0.9, head - k) * r, angle - wide / 2, wide)
            ca, sa = math.cos(angle), math.sin(angle)
            tail = max(0.95, head - 0.42)
            p.setPen(self._pen(spark, 0.7 * fade, thin * 1.6))
            p.drawLine(QLineF(ca * tail * r, sa * tail * r, ca * head * r, sa * head * r))


_TICKS = np.arange(_HIST, dtype=np.float64)
_BAND_SIGN = np.where(np.arange(_BANDS) % 2, -1.0, 1.0).astype(np.float32)
_RAY_A = np.arange(_RAYS) * (TAU / _RAYS)
_HALF_TURN = np.linspace(0, math.pi, 45)
_TICK_A = np.arange(120) * (TAU / 120)
_TICK_MAJOR = (np.arange(120) % 10 == 0).astype(np.float64)
_TICK_GAP = 0.5 + 0.5 * np.sin(_TICK_A * 3 + 0.8) * np.cos(_TICK_A * 2 - 1.1)
