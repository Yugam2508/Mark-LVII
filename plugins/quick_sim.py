"""
plugins/quick_sim.py — "run a simulation": small physics models solved on the spot, with a chart.

    "Simulate a ball thrown at 25 m/s at 40 degrees with air resistance"   system=projectile
    "How long does a 2 m pendulum swinging from 60 degrees take?"           system=pendulum
    "Show me a damped spring, 0.5 kg, k = 20, damping 0.4"                  system=oscillator
    "Orbit of a satellite 400 km up at 7.9 km/s"                             system=orbit
    "Charge an RC circuit, 10 kilohm and 100 microfarad, from 5 V"          system=rc
    "Cool a 90 °C coffee in a 20 °C room, k = 0.03 per minute"               system=cooling
    "Decay chain with half-lives 2 h then 5 h"                               system=decay
    "Solve dx/dt = v, dv/dt = -4*x - 0.2*v from x=1, v=0 for 20 s"          system=ode

Each model is integrated with a fixed-step RK4 (plenty for these), the key
numbers are worked out exactly where a closed form exists (and compared with
the simulation where it's interesting: large-angle vs small-angle pendulum,
drag vs vacuum range), and a chart appears on the HUD and in
reports/quick_sim/. Parameters are plain SI numbers; the assistant converts
anything else (physics_calc does units) before calling.

The ODE mode takes equations written in ordinary maths. They are parsed into a
syntax tree and only arithmetic, the listed functions and the named variables
are allowed, so no text the user says is ever executed as code.
"""
from __future__ import annotations

import ast
import datetime as dt
import math
import re
from pathlib import Path

import numpy as np

_BASE = Path(__file__).resolve().parent.parent
OUT_DIR = _BASE / "reports" / "quick_sim"
G0 = 9.80665
G_NEWTON = 6.67430e-11
M_EARTH, R_EARTH = 5.9722e24, 6.371e6

PLUGIN = {
    "name": "quick_sim",
    "description": (
        "Run a quick physics simulation and show a chart: projectile (with or without air "
        "resistance), pendulum (large-angle, damped), oscillator (mass-spring, damped, driven), "
        "orbit (around Earth or any mass), rc (RC/RL charging or discharging), cooling (Newton's "
        "law), decay (radioactive chain), or ode (the user's own equations). Pass SI numbers in "
        "'params' as name=value pairs, e.g. 'v0=25, angle=40, drag=0.47, mass=0.43, diameter=0.22'. "
        "Use for 'simulate', 'model', 'what happens if', 'plot the motion of'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "system": {"type": "STRING", "description":
                       "projectile | pendulum | oscillator | orbit | rc | cooling | decay | ode"},
            "params": {"type": "STRING", "description":
                       "name=value pairs. projectile: v0, angle (deg), height, drag (Cd), mass, diameter, "
                       "g. pendulum: length, amplitude (deg), damping (1/s), g. oscillator: mass, k, "
                       "damping (N s/m), x0, v0, force, freq (Hz). orbit: altitude or r0 (m), v0, "
                       "angle (deg from horizontal), central_mass, radius. rc: R, C (or L), V, discharge "
                       "(1/0). cooling: T0, Tenv, k (per minute). decay: N0, half_lives (list, s). "
                       "Any: t_end (s)."},
            "equations": {"type": "STRING", "description":
                          "For ode: 'dx/dt = v; dv/dt = -4*x - 0.2*v' (variables are the names after d)"},
            "initial": {"type": "STRING", "description": "For ode: 'x=1, v=0'"},
            "constants": {"type": "STRING", "description": "For ode: optional 'k=4, b=0.2'"},
        },
        "required": ["system"],
    },
    "brief": "Physics simulations with charts: projectile, pendulum, orbit, circuits, your own ODEs.",
}


# ── Integrator ────────────────────────────────────────────────────────────────

def rk4(f, y0, t_end: float, n: int = 4000, stop=None):
    """Fixed-step RK4. `stop(t, y)` returning True ends early, with the last step
    linearly interpolated to where stop's sign changed (stop returns a float there)."""
    y = np.asarray(y0, float)
    h = t_end / n
    ts, ys = [0.0], [y.copy()]
    t = 0.0
    prev = stop(t, y) if stop else None
    for _ in range(n):
        k1 = f(t, y)
        k2 = f(t + h / 2, y + h / 2 * k1)
        k3 = f(t + h / 2, y + h / 2 * k2)
        k4 = f(t + h, y + h * k3)
        y_new = y + h / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        t_new = t + h
        if not np.all(np.isfinite(y_new)):
            break
        if stop:
            cur = stop(t_new, y_new)
            if prev is not None and prev > 0 >= cur:
                a = prev / (prev - cur)
                ts.append(t + a * h)
                ys.append(y + a * (y_new - y))
                return np.array(ts), np.array(ys), True
            prev = cur
        t, y = t_new, y_new
        ts.append(t)
        ys.append(y.copy())
    return np.array(ts), np.array(ys), False


# ── Parameters ────────────────────────────────────────────────────────────────

def parse_params(text: str) -> dict:
    out: dict = {}
    for m in re.finditer(r"([A-Za-z_][A-Za-z_0-9]*)\s*[=:]\s*(\[[^\]]*\]|[-+]?[\d.]+(?:[eE][-+]?\d+)?)", text or ""):
        k, v = m.group(1).lower(), m.group(2)
        if v.startswith("["):
            out[k] = [float(x) for x in re.findall(r"[-+]?[\d.]+(?:[eE][-+]?\d+)?", v)]
        else:
            out[k] = float(v)
    return out


def _g(p, *names, default=None):
    for n in names:
        if n in p:
            return p[n]
    if default is None:
        raise ValueError(f"I need {names[0]}")
    return default


def _out(kind: str) -> Path:
    return OUT_DIR / f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}-{kind}.png"


def f3(v: float) -> str:
    if v == 0 or not math.isfinite(v):
        return str(round(v, 3)) if math.isfinite(v) else str(v)
    return f"{v:.4g}" if 1e-3 <= abs(v) < 1e6 else f"{v:.3e}"


# ── Models ────────────────────────────────────────────────────────────────────

def projectile(p: dict) -> tuple[str, str, Path]:
    from plugins import _plot
    v0 = _g(p, "v0", "speed", "v")
    ang = math.radians(_g(p, "angle", "theta", default=45.0))
    h0 = _g(p, "height", "h0", "y0", default=0.0)
    g = _g(p, "g", default=G0)
    cd = _g(p, "drag", "cd", default=0.0)
    m = _g(p, "mass", "m", default=0.0)
    d = _g(p, "diameter", "d", default=0.0)
    rho = _g(p, "rho", "air_density", default=1.225)
    area = math.pi * (d / 2) ** 2 if d else _g(p, "area", default=0.0)
    kq = 0.5 * rho * cd * area / m if (cd and m and area) else _g(p, "k", default=0.0)
    vx0, vy0 = v0 * math.cos(ang), v0 * math.sin(ang)
    # vacuum, exact
    t_flight = (vy0 + math.sqrt(vy0 ** 2 + 2 * g * h0)) / g
    rng = vx0 * t_flight
    hmax = h0 + vy0 ** 2 / (2 * g) if vy0 > 0 else h0
    t_end = 1.5 * t_flight + 1
    series = []
    tv = np.linspace(0, t_flight, 300)
    series.append((vx0 * tv, h0 + vy0 * tv - 0.5 * g * tv ** 2, "no air" if kq else "trajectory"))
    lines = [f"Launch {f3(v0)} m/s at {f3(math.degrees(ang))}° from {f3(h0)} m, g = {f3(g)} m/s²",
             f"No air: range {f3(rng)} m, peak {f3(hmax)} m, flight {f3(t_flight)} s"]
    spoken = f"Without air it flies {f3(rng)} metres, peaks at {f3(hmax)} metres and lands after {f3(t_flight)} seconds"
    marks = [(rng, 0.0, f"{f3(rng)} m")]
    if kq:
        def f(t, y):
            x, yy, vx, vy = y
            sp = math.hypot(vx, vy)
            return np.array([vx, vy, -kq * sp * vx, -g - kq * sp * vy])
        ts, ys, hit = rk4(f, [0, h0, vx0, vy0], t_end, 6000, stop=lambda t, y: y[1] + (1e-9 if t == 0 else 0))
        R, T = ys[-1, 0], ts[-1]
        H = ys[:, 1].max()
        vt = math.sqrt(g / kq)
        series.append((ys[:, 0], ys[:, 1], "with drag"))
        marks.append((R, 0.0, f"{f3(R)} m"))
        lines.append(f"With drag (k = {f3(kq)} 1/m, terminal speed {f3(vt)} m/s): range {f3(R)} m "
                     f"({100 * (R / rng - 1):+.0f}%), peak {f3(H)} m, flight {f3(T)} s, "
                     f"impact speed {f3(math.hypot(ys[-1, 2], ys[-1, 3]))} m/s")
        spoken = (f"With air resistance it goes {f3(R)} metres instead of {f3(rng)}, peaks at {f3(H)} "
                  f"metres and lands after {f3(T)} seconds")
        # best angle with drag, by a quick scan
        best = max(range(15, 76), key=lambda a: rk4(
            lambda t, y: f(t, y), [0, h0, v0 * math.cos(math.radians(a)), v0 * math.sin(math.radians(a))],
            t_end, 800, stop=lambda t, y: y[1] + (1e-9 if t == 0 else 0))[1][-1, 0])
        lines.append(f"Best launch angle with drag ≈ {best}° (45° in vacuum from the ground)")
    img = _plot.lines(_out("projectile"), series, title="Projectile", xlabel="distance (m)",
                      ylabel="height (m)", equal=True, marks=marks)
    return "\n".join(lines), spoken + ".", img


def pendulum(p: dict) -> tuple[str, str, Path]:
    from plugins import _plot
    L = _g(p, "length", "l")
    th0 = math.radians(_g(p, "amplitude", "angle", "theta0", default=10.0))
    g = _g(p, "g", default=G0)
    b = _g(p, "damping", "gamma", default=0.0)
    T0 = 2 * math.pi * math.sqrt(L / g)
    # exact large-angle period: T = 4 sqrt(L/g) K(sin(th0/2)), K by the AGM
    k = math.sin(abs(th0) / 2)
    a, bb = 1.0, math.sqrt(1 - k * k)
    for _ in range(30):
        a, bb = (a + bb) / 2, math.sqrt(a * bb)
    T = 2 * math.pi * math.sqrt(L / g) / a if k < 1 else math.inf
    t_end = _g(p, "t_end", default=min(10 * T if math.isfinite(T) else 60, 600))
    f = lambda t, y: np.array([y[1], -g / L * math.sin(y[0]) - b * y[1]])
    ts, ys, _ = rk4(f, [th0, 0.0], t_end, 6000)
    small = np.degrees(th0) * np.cos(2 * np.pi * ts / T0) * np.exp(-b * ts / 2)
    img = _plot.lines(_out("pendulum"), [(ts, np.degrees(ys[:, 0]), "exact"), (ts, small, "small-angle")],
                      title=f"Pendulum, {f3(L)} m from {f3(math.degrees(th0))}°", xlabel="time (s)",
                      ylabel="angle (°)")
    vmax = math.sqrt(2 * g * L * (1 - math.cos(th0)))
    text = (f"Small-angle period 2π√(L/g) = {f3(T0)} s\nExact period at {f3(math.degrees(th0))}° = {f3(T)} s "
            f"({100 * (T / T0 - 1):+.2f}%)\nSpeed at the bottom = {f3(vmax)} m/s")
    if b:
        text += f"\nDamping {f3(b)} 1/s: amplitude halves every {f3(2 * math.log(2) / b)} s"
    return text, (f"One swing there and back takes {f3(T)} seconds, {100 * (T / T0 - 1):.1f} percent longer "
                  f"than the small-angle formula's {f3(T0)}."), img


def oscillator(p: dict) -> tuple[str, str, Path]:
    from plugins import _plot
    m = _g(p, "mass", "m", default=1.0)
    k = _g(p, "k", "stiffness")
    c = _g(p, "damping", "c", "b", default=0.0)
    x0 = _g(p, "x0", default=0.1 if "force" not in p else 0.0)
    v0 = _g(p, "v0", default=0.0)
    F0 = _g(p, "force", "f0", default=0.0)
    fd = _g(p, "freq", "drive_freq", default=0.0)
    w0 = math.sqrt(k / m)
    zeta = c / (2 * math.sqrt(k * m))
    wd = 2 * math.pi * fd
    t_end = _g(p, "t_end", default=max(10 * 2 * math.pi / w0, (6 / (zeta * w0)) if zeta > 0 else 0, 1.0))
    t_end = min(t_end, 2000 * 2 * math.pi / w0)
    f = lambda t, y: np.array([y[1], (F0 * math.cos(wd * t) - c * y[1] - k * y[0]) / m])
    ts, ys, _ = rk4(f, [x0, v0], t_end, 8000)
    img = _plot.lines(_out("oscillator"), [(ts, ys[:, 0], "x(t)")], title="Mass on a spring",
                      xlabel="time (s)", ylabel="displacement (m)")
    kind = ("undamped" if zeta == 0 else "underdamped" if zeta < 1 else "critically damped"
            if abs(zeta - 1) < 1e-9 else "overdamped")
    text = [f"Natural frequency {f3(w0 / (2 * math.pi))} Hz (ω₀ = {f3(w0)} rad/s), period {f3(2 * math.pi / w0)} s",
            f"Damping ratio ζ = {f3(zeta)} → {kind}"]
    if 0 < zeta < 1:
        text.append(f"Q = {f3(1 / (2 * zeta))}, ring-down time 1/(ζω₀) = {f3(1 / (zeta * w0))} s")
    if F0 and fd:
        amp = F0 / m / math.sqrt((w0 ** 2 - wd ** 2) ** 2 + (2 * zeta * w0 * wd) ** 2)
        text.append(f"Driven at {f3(fd)} Hz: steady amplitude {f3(amp)} m")
        if zeta < 1 / math.sqrt(2):
            text.append(f"Resonance peak at {f3(w0 * math.sqrt(1 - 2 * zeta ** 2) / (2 * math.pi))} Hz")
    return "\n".join(text), f"It oscillates at {f3(w0 / (2 * math.pi))} hertz and is {kind}.", img


def orbit(p: dict) -> tuple[str, str, Path]:
    from plugins import _plot
    M = _g(p, "central_mass", "mass", "m", default=M_EARTH)
    Rb = _g(p, "radius", "body_radius", default=R_EARTH if M == M_EARTH else 0.0)
    r0 = _g(p, "r0", default=0.0) or Rb + _g(p, "altitude", "alt", "h")
    mu = G_NEWTON * M
    vc = math.sqrt(mu / r0)
    v0 = _g(p, "v0", "v", "speed", default=vc)
    ang = math.radians(_g(p, "angle", default=0.0))
    vr, vt = v0 * math.sin(ang), v0 * math.cos(ang)
    eps = v0 ** 2 / 2 - mu / r0
    h = r0 * vt
    e = math.sqrt(max(0.0, 1 + 2 * eps * h * h / mu ** 2))
    vesc = math.sqrt(2 * mu / r0)
    lines = [f"Start {f3(r0 / 1000)} km from the centre at {f3(v0)} m/s",
             f"Circular speed {f3(vc)} m/s, escape speed {f3(vesc)} m/s, eccentricity {f3(e)}"]
    if eps < 0:
        a = -mu / (2 * eps)
        T = 2 * math.pi * math.sqrt(a ** 3 / mu)
        rp, ra = a * (1 - e), a * (1 + e)
        lines.append(f"Bound: period {f3(T / 60)} min ({f3(T / 3600)} h), perigee {f3((rp - Rb) / 1000)} km, "
                     f"apogee {f3((ra - Rb) / 1000)} km above the surface")
        t_end = _g(p, "t_end", default=T * 1.02)
        spoken = f"It's in orbit: one lap takes {f3(T / 60)} minutes, between {f3((rp - Rb) / 1000)} and {f3((ra - Rb) / 1000)} kilometres up"
        if rp < Rb:
            lines.append("The orbit dips below the surface: it crashes.")
            spoken = f"That orbit hits the ground: its lowest point is {f3((Rb - rp) / 1000)} km below the surface"
    else:
        t_end = _g(p, "t_end", default=20 * r0 / v0)
        lines.append("Unbound: it escapes.")
        spoken = f"It escapes: {f3(v0)} metres per second is above the {f3(vesc)} needed"
    f = lambda t, y: np.array([y[2], y[3], *(-mu * y[:2] / (math.hypot(y[0], y[1]) ** 3))])
    ts, ys, _ = rk4(f, [r0, 0.0, vr, vt], t_end, 10000,
                    stop=(lambda t, y: math.hypot(y[0], y[1]) - Rb) if Rb else None)
    circ = np.linspace(0, 2 * np.pi, 200)
    series = [(ys[:, 0] / 1000, ys[:, 1] / 1000, "path")]
    if Rb:
        series.append((Rb / 1000 * np.cos(circ), Rb / 1000 * np.sin(circ), "surface"))
    img = _plot.lines(_out("orbit"), series, title="Orbit", xlabel="km", ylabel="km", equal=True)
    return "\n".join(lines), spoken + ".", img


def rc(p: dict) -> tuple[str, str, Path]:
    from plugins import _plot
    R = _g(p, "r", "resistance")
    V = _g(p, "v", "voltage", default=1.0)
    dis = bool(_g(p, "discharge", default=0.0))
    if "c" in p or "capacitance" in p:
        C = _g(p, "c", "capacitance")
        tau, what, unit, final = R * C, "capacitor voltage", "V", V
    else:
        Lh = _g(p, "l", "inductance")
        tau, what, unit, final = Lh / R, "current", "A", V / R
    t_end = _g(p, "t_end", default=5 * tau)
    ts = np.linspace(0, t_end, 600)
    y = final * (np.exp(-ts / tau) if dis else 1 - np.exp(-ts / tau))
    img = _plot.lines(_out("rc"), [(ts, y, what)], title=("Discharging" if dis else "Charging") + f", τ = {f3(tau)} s",
                      xlabel="time (s)", ylabel=f"{what} ({unit})", marks=[(tau, float(final * (math.exp(-1) if dis else 1 - math.exp(-1))), "τ")])
    text = (f"Time constant τ = {f3(tau)} s\n63% after τ, 95% after 3τ = {f3(3 * tau)} s, 99.3% after 5τ = {f3(5 * tau)} s\n"
            f"Half-way after τ ln2 = {f3(tau * math.log(2))} s")
    return text, f"The time constant is {f3(tau)} s; it's essentially done after {f3(5 * tau)} s.", img


def cooling(p: dict) -> tuple[str, str, Path]:
    from plugins import _plot
    T0 = _g(p, "t0", "start")
    Te = _g(p, "tenv", "room", "ambient", default=20.0)
    k = _g(p, "k", "rate")
    target = _g(p, "target", default=float("nan"))
    t_end = _g(p, "t_end", default=5 / k)
    ts = np.linspace(0, t_end, 400)
    T = Te + (T0 - Te) * np.exp(-k * ts)
    text = f"T(t) = {f3(Te)} + {f3(T0 - Te)}·e^(−{f3(k)} t)\nHalf the difference gone every {f3(math.log(2) / k)} min"
    spoken = f"It loses half its temperature difference every {f3(math.log(2) / k)} minutes"
    if math.isfinite(target) and (target - Te) / (T0 - Te) > 0:
        tt = -math.log((target - Te) / (T0 - Te)) / k
        text += f"\nReaches {f3(target)}° after {f3(tt)} min"
        spoken = f"It reaches {f3(target)} degrees after {f3(tt)} minutes"
    img = _plot.lines(_out("cooling"), [(ts, T, "temperature")], title="Newton's cooling", xlabel="time (min)",
                      ylabel="temperature (°)")
    return text, spoken + ".", img


def decay(p: dict) -> tuple[str, str, Path]:
    from plugins import _plot
    N0 = _g(p, "n0", default=1000.0)
    hl = p.get("half_lives") or p.get("half_life") or p.get("halflife")
    if hl is None:
        raise ValueError("I need half_lives")
    hl = hl if isinstance(hl, list) else [hl]
    lam = [math.log(2) / h for h in hl]
    n = len(lam)
    t_end = _g(p, "t_end", default=6 * max(hl))
    f = lambda t, y: np.array([(-lam[i] * y[i] if i < n else 0.0) + (lam[i - 1] * y[i - 1] if i > 0 else 0.0)
                               for i in range(n + 1)])
    ts, ys, _ = rk4(f, [N0] + [0.0] * n, t_end, 4000)
    names = [chr(ord("A") + i) for i in range(n + 1)]
    img = _plot.lines(_out("decay"), [(ts, ys[:, i], names[i] + (" (stable)" if i == n else ""))
                                       for i in range(n + 1)], title="Decay chain", xlabel="time (s)",
                      ylabel="amount")
    text = "\n".join(f"{names[i]} → {names[i + 1]}: half-life {f3(hl[i])} s, mean life {f3(1 / lam[i])} s"
                     for i in range(n))
    if n >= 2 and lam[0] != lam[1]:
        tm = math.log(lam[1] / lam[0]) / (lam[1] - lam[0])
        text += f"\n{names[1]} peaks at t = {f3(tm)} s"
    return text, f"Here's the decay of {N0:g} units through {n} step{'s' if n > 1 else ''}.", img


# ── User ODEs ─────────────────────────────────────────────────────────────────

_OK_NODES = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Name, ast.Load, ast.Call, ast.Constant,
             ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd, ast.Mod)
_FUNCS = {"sin": np.sin, "cos": np.cos, "tan": np.tan, "exp": np.exp, "log": np.log, "ln": np.log,
          "sqrt": np.sqrt, "abs": np.abs, "tanh": np.tanh, "sinh": np.sinh, "cosh": np.cosh,
          "atan": np.arctan, "asin": np.arcsin, "acos": np.arccos, "sign": np.sign}
_CONST = {"pi": math.pi, "e": math.e, "g": G0}


def compile_expr(src: str, names: set[str]):
    src = src.replace("^", "**").replace("·", "*").replace("−", "-")
    tree = ast.parse(src.strip(), mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, _OK_NODES):
            raise ValueError(f"'{src.strip()}' uses something other than arithmetic")
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in _FUNCS):
            raise ValueError(f"unknown function in '{src.strip()}'")
        if isinstance(node, ast.Name) and node.id not in names | set(_FUNCS) | set(_CONST) | {"t"}:
            raise ValueError(f"'{node.id}' isn't a variable or constant I was given")
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            raise ValueError("only numbers are allowed")
    code = compile(tree, "<ode>", "eval")
    return lambda env: eval(code, {"__builtins__": {}}, env)   # tree checked above: arithmetic only


def ode(equations: str, initial: str, constants: str = "", t_end: float = 10.0) -> tuple[str, str, Path]:
    from plugins import _plot
    eqs = [e for e in re.split(r"[;\n]|,\s*(?=d\w+\s*/\s*dt)", equations or "") if e.strip()]
    pairs = []
    for e in eqs:
        m = re.fullmatch(r"\s*(?:d\s*([A-Za-z_]\w*)\s*/\s*dt|([A-Za-z_]\w*)\s*'\s*)\s*=\s*(.+)", e)
        if not m:
            raise ValueError(f"write each equation as 'dx/dt = ...'; I couldn't read '{e.strip()}'")
        pairs.append((m.group(1) or m.group(2), m.group(3)))
    if not pairs:
        raise ValueError("give the equations, e.g. 'dx/dt = v; dv/dt = -x'")
    var = [v for v, _ in pairs]
    consts = {k: float(v) for k, v in parse_params(constants).items()}
    init = parse_params(initial)
    init_l = {k.lower(): v for k, v in init.items()}
    y0 = []
    for v in var:
        if v in init:
            y0.append(float(init[v]))
        elif v.lower() in init_l:
            y0.append(float(init_l[v.lower()]))
        else:
            raise ValueError(f"I need a starting value for {v}")
    fns = [compile_expr(rhs, set(var) | set(consts)) for _, rhs in pairs]

    def f(t, y):
        env = dict(_CONST)
        env.update(_FUNCS)
        env.update(consts)
        env.update(zip(var, y))
        env["t"] = t
        return np.array([float(fn(env)) for fn in fns])

    ts, ys, _ = rk4(f, y0, t_end, 6000)
    if ts[-1] < t_end * 0.999:
        note = f"\nThe solution blew up at t ≈ {f3(ts[-1])}."
    else:
        note = ""
    img = _plot.lines(_out("ode"), [(ts, ys[:, i], var[i]) for i in range(len(var))], title="Solution",
                      xlabel="t", ylabel=", ".join(var))
    text = "\n".join(f"d{v}/dt = {rhs.strip()}" for v, rhs in pairs) + "\n\n" + "\n".join(
        f"{v}: start {f3(ys[0, i])}, end {f3(ys[-1, i])}, min {f3(ys[:, i].min())}, max {f3(ys[:, i].max())}"
        for i, v in enumerate(var)) + note
    return text, (f"Solved to t = {f3(ts[-1])}: " + ", ".join(f"{v} ends at {f3(ys[-1, i])}" for i, v in enumerate(var))
                  + "."), img


SYSTEMS = {"projectile": projectile, "pendulum": pendulum, "oscillator": oscillator, "spring": oscillator,
           "orbit": orbit, "rc": rc, "rl": rc, "circuit": rc, "cooling": cooling, "decay": decay}


def simulate(parameters: dict) -> tuple[str, str, Path]:
    system = str(parameters.get("system") or "").strip().lower()
    p = parse_params(str(parameters.get("params") or ""))
    if system == "ode" or (not system and parameters.get("equations")):
        return ode(str(parameters.get("equations") or ""), str(parameters.get("initial") or ""),
                   str(parameters.get("constants") or ""), float(p.get("t_end", 10.0)))
    fn = SYSTEMS.get(system) or next((v for k, v in SYSTEMS.items() if k in system), None)
    if fn is None:
        raise ValueError(f"I can simulate {', '.join(sorted(set(SYSTEMS) - {'spring', 'rl', 'circuit'}))} or your own equations")
    return fn(p)


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        text, spoken, img = simulate(parameters or {})
    except ValueError as e:
        return f"Sir, {e}."
    except (OverflowError, ZeroDivisionError):
        return "Sir, those numbers make the model blow up; check for a zero or a huge value."
    except Exception as e:
        return f"Sir, the simulation failed: {e}"
    if player is not None:
        try:
            title = f"SIM · {str(parameters.get('system') or 'ode').upper()}"
            player.show_content(title, text + f"\n\nChart: {img}")
            if hasattr(player, "show_image"):
                player.show_image(str(img), title)
        except Exception:
            pass
    return spoken
