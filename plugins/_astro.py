"""
plugins/_astro.py — where the Sun, Moon and planets are, with no package and no internet.

Low-precision formulas, good to a few arcminutes for the Sun and planets and
about a quarter of a degree for the Moon (rise and set times to a minute or two),
which is all "what's in the sky tonight" needs:

    Sun      Astronomical Almanac low-precision formulas
    Moon     Almanac low-precision series (longitude, latitude, parallax)
    Planets  JPL "Approximate Positions of the Planets", Keplerian elements and
             rates valid 1800–2050 (Standish), Table 1

Everything works in UT as aware datetimes. Altitudes are geometric except where
a rise/set threshold includes refraction (−0.833° for the Sun, +0.125° for the
Moon's centre after parallax and semi-diameter).
"""
from __future__ import annotations

import datetime as dt
import math

UTC = dt.timezone.utc
D2R, R2D = math.pi / 180, 180 / math.pi
OBLIQ_J2000 = 23.43928

# a [au], e, I [deg], L [deg], long.peri [deg], long.node [deg]; then rates per century
ELEMENTS = {
    "Mercury": ((0.38709927, 0.20563593, 7.00497902, 252.25032350, 77.45779628, 48.33076593),
                (0.00000037, 0.00001906, -0.00594749, 149472.67411175, 0.16047689, -0.12534081)),
    "Venus":   ((0.72333566, 0.00677672, 3.39467605, 181.97909950, 131.60246718, 76.67984255),
                (0.00000390, -0.00004107, -0.00078890, 58517.81538729, 0.00268329, -0.27769418)),
    "Earth":   ((1.00000261, 0.01671123, -0.00001531, 100.46457166, 102.93768193, 0.0),
                (0.00000562, -0.00004392, -0.01294668, 35999.37244981, 0.32327364, 0.0)),
    "Mars":    ((1.52371034, 0.09339410, 1.84969142, -4.55343205, -23.94362959, 49.55953891),
                (0.00001847, 0.00007882, -0.00813131, 19140.30268499, 0.44441088, -0.29257343)),
    "Jupiter": ((5.20288700, 0.04838624, 1.30439695, 34.39644051, 14.72847983, 100.47390909),
                (-0.00011607, -0.00013253, -0.00183714, 3034.74612775, 0.21252668, 0.20469106)),
    "Saturn":  ((9.53667594, 0.05386179, 2.48599187, 49.95424423, 92.59887831, 113.66242448),
                (-0.00125060, -0.00050991, 0.00193609, 1222.49362201, -0.41897216, -0.28867794)),
    "Uranus":  ((19.18916464, 0.04725744, 0.77263783, 313.23810451, 170.95427630, 74.01692503),
                (-0.00196176, -0.00004397, -0.00242939, 428.48202785, 0.40805281, 0.04240589)),
    "Neptune": ((30.06992276, 0.00859048, 1.77004347, -55.12002969, 44.96476227, 131.78422574),
                (0.00026291, 0.00005105, 0.00035372, 218.45945325, -0.32241464, -0.00508664)),
}
PLANETS = ["Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune"]
NAKED_EYE = {"Mercury", "Venus", "Mars", "Jupiter", "Saturn"}


def jd(t: dt.datetime) -> float:
    t = t.astimezone(UTC)
    return 2440587.5 + t.timestamp() / 86400.0


def _rev(x: float) -> float:
    return x % 360.0


def gmst_deg(t: dt.datetime) -> float:
    d = jd(t) - 2451545.0
    return _rev(280.46061837 + 360.98564736629 * d)


def ecl_to_eq(lon: float, lat: float, eps: float = OBLIQ_J2000) -> tuple[float, float]:
    """Ecliptic (deg) to RA, Dec (deg)."""
    l, b, e = lon * D2R, lat * D2R, eps * D2R
    ra = math.atan2(math.sin(l) * math.cos(e) - math.tan(b) * math.sin(e), math.cos(l))
    dec = math.asin(math.sin(b) * math.cos(e) + math.cos(b) * math.sin(e) * math.sin(l))
    return _rev(ra * R2D), dec * R2D


def alt_az(ra: float, dec: float, t: dt.datetime, lat: float, lon: float) -> tuple[float, float]:
    """Altitude and azimuth (deg, azimuth from north through east)."""
    ha = (gmst_deg(t) + lon - ra) * D2R
    d, p = dec * D2R, lat * D2R
    sin_alt = math.sin(d) * math.sin(p) + math.cos(d) * math.cos(p) * math.cos(ha)
    alt = math.asin(max(-1.0, min(1.0, sin_alt)))
    az = math.atan2(-math.sin(ha) * math.cos(d), math.sin(d) * math.cos(p) - math.cos(d) * math.sin(p) * math.cos(ha))
    return alt * R2D, _rev(az * R2D)


# ── Sun and Moon ──────────────────────────────────────────────────────────────

def sun_ecliptic(t: dt.datetime) -> tuple[float, float]:
    """Apparent ecliptic longitude (deg) and distance (au)."""
    n = jd(t) - 2451545.0
    L = _rev(280.460 + 0.9856474 * n)
    g = _rev(357.528 + 0.9856003 * n) * D2R
    lam = L + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)
    r = 1.00014 - 0.01671 * math.cos(g) - 0.00014 * math.cos(2 * g)
    return _rev(lam), r


def sun_radec(t: dt.datetime) -> tuple[float, float]:
    n = jd(t) - 2451545.0
    lam, _ = sun_ecliptic(t)
    return ecl_to_eq(lam, 0.0, 23.439 - 0.0000004 * n)


def moon_ecliptic(t: dt.datetime) -> tuple[float, float, float]:
    """Geocentric ecliptic longitude, latitude (deg) and horizontal parallax (deg)."""
    T = (jd(t) - 2451545.0) / 36525.0
    s = lambda a, b: math.sin((a + b * T) * D2R)
    c = lambda a, b: math.cos((a + b * T) * D2R)
    lam = (218.32 + 481267.881 * T + 6.29 * s(135.0, 477198.87) - 1.27 * s(259.3, -413335.36)
           + 0.66 * s(235.7, 890534.22) + 0.21 * s(269.9, 954397.74) - 0.19 * s(357.5, 35999.05)
           - 0.11 * s(186.5, 966404.03))
    beta = (5.13 * s(93.3, 483202.02) + 0.28 * s(228.2, 960400.89) - 0.28 * s(318.3, 6003.15)
            - 0.17 * s(217.6, -407332.21))
    par = (0.9508 + 0.0518 * c(135.0, 477198.87) + 0.0095 * c(259.3, -413335.36)
           + 0.0078 * c(235.7, 890534.22) + 0.0028 * c(269.9, 954397.74))
    return _rev(lam), beta, par


def moon_radec(t: dt.datetime) -> tuple[float, float, float]:
    lam, beta, par = moon_ecliptic(t)
    ra, dec = ecl_to_eq(lam, beta)
    return ra, dec, par


def moon_alt_az(t: dt.datetime, lat: float, lon: float) -> tuple[float, float]:
    """Topocentric (parallax-corrected) altitude and azimuth."""
    ra, dec, par = moon_radec(t)
    alt, az = alt_az(ra, dec, t, lat, lon)
    return alt - par * math.cos(alt * D2R), az


def moon_phase(t: dt.datetime) -> dict:
    """Elongation, illuminated fraction, waxing, age-like angle and a name."""
    sl, _ = sun_ecliptic(t)
    ml, mb, _ = moon_ecliptic(t)
    phase_angle = _rev(ml - sl)                   # 0 new, 180 full
    cos_el = math.cos(mb * D2R) * math.cos((ml - sl) * D2R)
    frac = (1 - cos_el) / 2
    waxing = phase_angle < 180
    names = [(22.5, "new moon"), (67.5, "waxing crescent"), (112.5, "first quarter"), (157.5, "waxing gibbous"),
             (202.5, "full moon"), (247.5, "waning gibbous"), (292.5, "last quarter"), (337.5, "waning crescent"),
             (360.1, "new moon")]
    name = next(n for lim, n in names if phase_angle < lim)
    if frac < 0.02:
        name = "new moon"
    elif frac > 0.98:
        name = "full moon"
    elif name in ("new moon", "full moon"):
        name = ("waxing " if waxing else "waning ") + ("crescent" if frac < 0.5 else "gibbous")
    return {"angle": phase_angle, "illuminated": frac, "waxing": waxing, "name": name}


def next_phase(t: dt.datetime, target: float) -> dt.datetime:
    """Next time the Moon–Sun longitude difference equals `target` (0 new, 90, 180 full, 270)."""
    def f(x):
        sl, _ = sun_ecliptic(x)
        ml, _, _ = moon_ecliptic(x)
        return ((ml - sl - target + 180) % 360) - 180
    step = dt.timedelta(hours=6)
    a, fa = t, f(t)
    for _ in range(4 * 32):
        b = a + step
        fb = f(b)
        if fa < 0 <= fb and fb - fa < 90:
            for _ in range(40):
                m = a + (b - a) / 2
                if f(m) < 0:
                    a = m
                else:
                    b = m
            return b
        a, fa = b, fb
    return t


# ── Planets ───────────────────────────────────────────────────────────────────

def _helio(name: str, T: float) -> tuple[float, float, float]:
    """Heliocentric ecliptic J2000 x, y, z (au)."""
    (a0, e0, i0, L0, w0, O0), (da, de, di, dL, dw, dO) = ELEMENTS[name]
    a, e, I = a0 + da * T, e0 + de * T, (i0 + di * T) * D2R
    L, wbar, O = L0 + dL * T, w0 + dw * T, O0 + dO * T
    w = (wbar - O) * D2R
    M = ((L - wbar + 180) % 360 - 180) * D2R
    E = M + e * math.sin(M)
    for _ in range(30):
        dE = (M - (E - e * math.sin(E))) / (1 - e * math.cos(E))
        E += dE
        if abs(dE) < 1e-12:
            break
    xp, yp = a * (math.cos(E) - e), a * math.sqrt(1 - e * e) * math.sin(E)
    O = O * D2R
    cw, sw, cO, sO, cI, sI = math.cos(w), math.sin(w), math.cos(O), math.sin(O), math.cos(I), math.sin(I)
    x = (cw * cO - sw * sO * cI) * xp + (-sw * cO - cw * sO * cI) * yp
    y = (cw * sO + sw * cO * cI) * xp + (-sw * sO + cw * cO * cI) * yp
    z = (sw * sI) * xp + (cw * sI) * yp
    return x, y, z


def planet_radec(name: str, t: dt.datetime) -> tuple[float, float, float]:
    """Geocentric RA, Dec (deg) and distance (au), with light time."""
    T = (jd(t) - 2451545.0) / 36525.0
    ex, ey, ez = _helio("Earth", T)
    x, y, z = _helio(name, T)
    dist = math.dist((x, y, z), (ex, ey, ez))
    x, y, z = _helio(name, T - dist * 0.0057755183 / 36525.0)   # light time
    gx, gy, gz = x - ex, y - ey, z - ez
    lon = math.atan2(gy, gx) * R2D
    lat = math.atan2(gz, math.hypot(gx, gy)) * R2D
    ra, dec = ecl_to_eq(lon, lat)
    return ra, dec, math.sqrt(gx * gx + gy * gy + gz * gz)


def elongation(name: str, t: dt.datetime) -> float:
    ra, dec, _ = planet_radec(name, t)
    sra, sdec = sun_radec(t)
    c = (math.sin(dec * D2R) * math.sin(sdec * D2R)
         + math.cos(dec * D2R) * math.cos(sdec * D2R) * math.cos((ra - sra) * D2R))
    return math.acos(max(-1, min(1, c))) * R2D


# ── Rise / set search ─────────────────────────────────────────────────────────

def body_alt(body: str, t: dt.datetime, lat: float, lon: float) -> tuple[float, float]:
    if body == "Sun":
        return alt_az(*sun_radec(t), t, lat, lon)
    if body == "Moon":
        return moon_alt_az(t, lat, lon)
    ra, dec, _ = planet_radec(body, t)
    return alt_az(ra, dec, t, lat, lon)


HORIZON = {"Sun": -0.833, "Moon": 0.125}


def crossings(body: str, start: dt.datetime, end: dt.datetime, lat: float, lon: float,
              h0: float | None = None, step_min: int = 10) -> list[tuple[dt.datetime, str]]:
    """Times the body crosses altitude h0 between start and end: [(time, 'rise'|'set')]."""
    h0 = HORIZON.get(body, -0.5667) if h0 is None else h0
    out = []
    step = dt.timedelta(minutes=step_min)
    a = start
    fa = body_alt(body, a, lat, lon)[0] - h0
    while a < end:
        b = min(a + step, end)
        fb = body_alt(body, b, lat, lon)[0] - h0
        if (fa < 0) != (fb < 0):
            lo, hi, flo = a, b, fa
            for _ in range(25):
                m = lo + (hi - lo) / 2
                fm = body_alt(body, m, lat, lon)[0] - h0
                if (fm < 0) == (flo < 0):
                    lo, flo = m, fm
                else:
                    hi = m
            out.append((hi, "rise" if fa < 0 else "set"))
        a, fa = b, fb
    return out


def compass(az: float) -> str:
    pts = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]
    return pts[int((az + 22.5) // 45) % 8]
