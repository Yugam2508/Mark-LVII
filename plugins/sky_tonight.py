"""
plugins/sky_tonight.py — what's in the sky tonight, from your own window.

    "What's in the sky tonight?"           sun, twilight, moon, every planet you can see and where
    "When's sunset?" / "when does it get dark?"
    "What phase is the moon?" / "when's the next full moon?"
    "Where's Jupiter right now?"
    "Where's the space station?"           live ISS position, and whether it's above your horizon

Positions are computed on the PC (plugins/_astro.py: no package, no internet;
planets to a few arcminutes, rise/set to a minute or two). Location: the
latitude/longitude in settings, else the home city (geocoded once, the same way
the weather does). Online extras, both optional: tonight's cloud cover from
Open-Meteo, and the ISS from wheretheiss.at.
"""
from __future__ import annotations

import datetime as dt
import math

from plugins import _astro as A

UTC = dt.timezone.utc
NAMESPACE = "sky_tonight"

PLUGIN = {
    "name": "sky_tonight",
    "description": (
        "Astronomy for the user's location: tonight's sky (sunset, darkness, moon phase and "
        "rise/set, which planets are visible, when and in which direction), sunrise/sunset and "
        "twilight times, moon phase and next new/full moon, where a planet is right now, and the "
        "live position of the International Space Station. Use for stargazing, 'when does it get "
        "dark', 'what's that bright star' (usually a planet), 'where is the ISS'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["tonight", "sun", "moon", "planet", "iss"]},
            "body": {"type": "STRING", "description": "For planet: Mercury, Venus, Mars, Jupiter, Saturn, Uranus, Neptune"},
            "city": {"type": "STRING", "description": "Optional place; default is the user's location"},
            "date": {"type": "STRING", "description": "Optional YYYY-MM-DD (default today)"},
        },
        "required": [],
    },
    "brief": "Tonight's sky: planets, moon, sunset, ISS.",
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "SKY TONIGHT",
    "fields": [
        {"key": "lat", "label": "Latitude (empty = home city)", "type": "text", "placeholder": "1.35"},
        {"key": "lon", "label": "Longitude, east positive", "type": "text", "placeholder": "103.82"},
    ],
}


def location(city: str = "") -> tuple[float, float, str]:
    if not city:
        try:
            from memory.config_manager import get_plugin_config
            c = get_plugin_config(NAMESPACE)
            if str(c.get("lat") or "").strip() and str(c.get("lon") or "").strip():
                return float(c["lat"]), float(c["lon"]), "your location"
        except (ValueError, Exception):
            pass
    from core import weather
    city = (city or "").strip() or weather.home_city()
    if not city:
        raise ValueError("I don't know where you are. Tell me your city, or set it in ⚙ → SKY TONIGHT")
    g = weather.geocode(city)
    return float(g["lat"]), float(g["lon"]), g.get("name") or city


def _local(t: dt.datetime) -> str:
    return t.astimezone().strftime("%H:%M")


def _day_start(date: str = "") -> dt.datetime:
    if date:
        d = dt.date.fromisoformat(date[:10])
    else:
        d = dt.datetime.now().astimezone().date()
    return dt.datetime(d.year, d.month, d.day).astimezone()      # local midnight


def sun_times(lat: float, lon: float, start: dt.datetime) -> dict:
    end = start + dt.timedelta(days=1, hours=12)
    out = {}
    for key, h0 in (("", None), ("civil", -6.0), ("nautical", -12.0), ("astro", -18.0)):
        for t, kind in A.crossings("Sun", start, end, lat, lon, h0):
            if kind == "set" and f"{key}set" not in out and t < start + dt.timedelta(days=1):
                out[f"{key}set"] = t
            elif kind == "rise" and f"{key}rise" not in out and t < start + dt.timedelta(days=1) and t < out.get(f"{key}set", end):
                out[f"{key}rise"] = t
            elif kind == "rise" and f"{key}set" in out and t > out[f"{key}set"] and f"next_{key}rise" not in out:
                out[f"next_{key}rise"] = t
    return out


def _clouds(lat: float, lon: float, start: dt.datetime, end: dt.datetime) -> str:
    try:
        import requests
        r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=6, params={
            "latitude": lat, "longitude": lon, "hourly": "cloud_cover", "timezone": "UTC", "forecast_days": 3})
        h = r.json().get("hourly") or {}
        vals = [c for ts, c in zip(h.get("time", []), h.get("cloud_cover", []))
                if c is not None and start <= dt.datetime.fromisoformat(ts).replace(tzinfo=UTC) <= end]
        if not vals:
            return ""
        avg = sum(vals) / len(vals)
        word = "clear" if avg < 20 else "mostly clear" if avg < 45 else "partly cloudy" if avg < 70 else "cloudy"
        return f"{word} ({avg:.0f}% cloud on average)"
    except Exception:
        return ""


def tonight(lat: float, lon: float, place: str, start: dt.datetime, online: bool = True) -> tuple[str, str]:
    st = sun_times(lat, lon, start)
    dusk = st.get("civilset") or st.get("set") or (start + dt.timedelta(hours=19))
    dawn = st.get("next_civilrise") or st.get("next_rise") or (start + dt.timedelta(days=1, hours=6))
    lines = [f"Sky over {place}, {start.strftime('%a %d %b')}"]
    if "set" in st:
        lines.append(f"Sunset {_local(st['set'])}" + (f", dark (sun 12° down) by {_local(st['nauticalset'])}"
                                                      if "nauticalset" in st else "")
                     + (f", sunrise {_local(st['next_rise'])}" if "next_rise" in st else ""))
    ph = A.moon_phase(dusk)
    mc = A.crossings("Moon", start, start + dt.timedelta(days=1, hours=12), lat, lon)
    mrise = next((t for t, k in mc if k == "rise" and t > start + dt.timedelta(hours=6)), None)
    mset = next((t for t, k in mc if k == "set" and t > dusk - dt.timedelta(hours=6)), None)
    moon_line = f"Moon: {ph['name']}, {ph['illuminated'] * 100:.0f}% lit"
    if mrise:
        moon_line += f", rises {_local(mrise)}"
    if mset:
        moon_line += f", sets {_local(mset)}"
    lines.append(moon_line)
    # Sample the night every 15 minutes for each planet.
    n = max(2, int((dawn - dusk).total_seconds() // 900))
    times = [dusk + (dawn - dusk) * i / n for i in range(n + 1)]
    seen, spoken_bits = [], []
    for name in A.PLANETS:
        if A.elongation(name, dusk) < 12:
            continue
        samples = [(t, *A.body_alt(name, t, lat, lon)) for t in times]
        up = [s for s in samples if s[1] > 10]
        if not up:
            continue
        best = max(up, key=lambda s: s[1])
        first, last = up[0][0], up[-1][0]
        span = ("all night" if first == times[0] and last == times[-1] else
                f"from {_local(first)}" if last == times[-1] else
                f"until {_local(last)}" if first == times[0] else f"{_local(first)}–{_local(last)}")
        eye = "" if name in A.NAKED_EYE else " (binoculars/telescope)"
        lines.append(f"{name}{eye}: {span}, highest {best[1]:.0f}° in the {A.compass(best[2])} around {_local(best[0])}")
        seen.append(name)
        if name in A.NAKED_EYE:
            first_dir = A.compass(up[0][2])
            spoken_bits.append(f"{name} {span} in the {A.compass(best[2])}" if span != "all night"
                               else f"{name} all night, starting in the {first_dir}")
    if not seen:
        lines.append("No planets well placed tonight.")
    if online:
        cl = _clouds(lat, lon, dusk.astimezone(UTC), dawn.astimezone(UTC))
        if cl:
            lines.append(f"Weather tonight: {cl}")
    spoken = (f"Sunset is at {_local(st['set'])}. " if "set" in st else "")
    spoken += f"The moon is a {ph['name']}, {ph['illuminated'] * 100:.0f} percent lit. "
    spoken += ("You can see " + "; ".join(spoken_bits) + "." if spoken_bits
               else "No bright planets are well placed tonight.")
    return "\n".join(lines), spoken


def moon_report(lat: float, lon: float, start: dt.datetime) -> tuple[str, str]:
    now = dt.datetime.now(UTC)
    ph = A.moon_phase(now)
    nf, nn = A.next_phase(now, 180), A.next_phase(now, 0)
    fq, lq = A.next_phase(now, 90), A.next_phase(now, 270)
    lines = [f"Moon now: {ph['name']}, {ph['illuminated'] * 100:.0f}% lit",
             f"Next full moon: {nf.astimezone():%a %d %b %H:%M}", f"Next new moon: {nn.astimezone():%a %d %b %H:%M}",
             f"Next first quarter: {fq.astimezone():%a %d %b}", f"Next last quarter: {lq.astimezone():%a %d %b}"]
    alt, az = A.moon_alt_az(now, lat, lon)
    lines.append(f"Right now it's {'up, ' + f'{alt:.0f}° high in the ' + A.compass(az) if alt > 0 else 'below the horizon'}")
    days = (nf - now).total_seconds() / 86400
    return "\n".join(lines), (f"It's a {ph['name']}, {ph['illuminated'] * 100:.0f} percent lit; the next full moon "
                              f"is {nf.astimezone():%A %d %B}, in {days:.0f} day{'s' if round(days) != 1 else ''}.")


def sun_report(lat: float, lon: float, start: dt.datetime, place: str) -> tuple[str, str]:
    st = sun_times(lat, lon, start)
    if "set" not in st and "rise" not in st:
        alt = A.body_alt("Sun", start + dt.timedelta(hours=12), lat, lon)[0]
        return ("Polar day: the sun doesn't set." if alt > 0 else "Polar night: the sun doesn't rise."), \
               ("The sun doesn't set today." if alt > 0 else "The sun doesn't rise today.")
    order = [("astrorise", "Astronomical dawn"), ("nauticalrise", "Nautical dawn"), ("civilrise", "Civil dawn"),
             ("rise", "Sunrise"), ("set", "Sunset"), ("civilset", "Civil dusk"), ("nauticalset", "Nautical dusk"),
             ("astroset", "Astronomical dusk (fully dark)")]
    lines = [f"{place}, {start:%a %d %b}"] + [f"{label}: {_local(st[k])}" for k, label in order if k in st]
    if "rise" in st and "set" in st:
        length = st["set"] - st["rise"]
        lines.append(f"Daylight: {int(length.total_seconds() // 3600)} h {int(length.total_seconds() % 3600 // 60)} min")
        noon = st["rise"] + length / 2
        lines.append(f"Solar noon ≈ {_local(noon)}, sun {A.body_alt('Sun', noon, lat, lon)[0]:.0f}° high")
    spoken = (f"Sunrise {_local(st['rise'])}, sunset {_local(st['set'])}" if "rise" in st and "set" in st
              else "Here are today's sun times")
    if "civilset" in st:
        spoken += f", and it's dark by about {_local(st['civilset'])}"
    return "\n".join(lines), spoken + "."


def planet_report(name: str, lat: float, lon: float) -> tuple[str, str]:
    key = next((p for p in A.PLANETS if p.lower() == name.strip().lower()), None)
    if key is None:
        raise ValueError(f"I can find {', '.join(A.PLANETS)}, the Sun and the Moon")
    now = dt.datetime.now(UTC)
    ra, dec, dist = A.planet_radec(key, now)
    alt, az = A.body_alt(key, now, lat, lon)
    el = A.elongation(key, now)
    cr = A.crossings(key, now, now + dt.timedelta(days=1), lat, lon)
    nxt = ", ".join(f"{k}s {_local(t)}" for t, k in cr[:2])
    where = f"{alt:.0f}° high in the {A.compass(az)}" if alt > 0 else "below the horizon"
    lt = dist * 499.005 / 60
    text = (f"{key}: {where} (azimuth {az:.0f}°)\n{nxt}\nDistance {dist:.3f} au ({dist * 149.598:.0f} million km, "
            f"light takes {lt:.1f} min)\n{el:.0f}° from the Sun" + (" — lost in the glare" if el < 12 else ""))
    spoken = f"{key} is {where}" + (f"; it {nxt.split(',')[0]}" if nxt else "") + \
             f". It's {dist * 149.598:.0f} million kilometres away."
    return text, spoken


def iss_report(lat: float, lon: float) -> tuple[str, str]:
    import requests
    try:
        d = requests.get("https://api.wheretheiss.at/v1/satellites/25544", timeout=8).json()
        slat, slon, alt_km = float(d["latitude"]), float(d["longitude"]), float(d["altitude"])
        vis = d.get("visibility", "")
    except Exception as e:
        raise ValueError(f"I couldn't reach the ISS tracker ({type(e).__name__})")
    # elevation of the station from the user (spherical Earth)
    R = 6371.0
    def ecef(la, lo, h):
        la, lo = math.radians(la), math.radians(lo)
        return ((R + h) * math.cos(la) * math.cos(lo), (R + h) * math.cos(la) * math.sin(lo), (R + h) * math.sin(la))
    o, s = ecef(lat, lon, 0), ecef(slat, slon, alt_km)
    v = [b - a for a, b in zip(o, s)]
    rng = math.sqrt(sum(x * x for x in v))
    up = [x / R for x in o]
    elev = math.degrees(math.asin(sum(a * b for a, b in zip(v, up)) / rng))
    ground = R * math.acos(max(-1, min(1, math.sin(math.radians(lat)) * math.sin(math.radians(slat)) +
                                        math.cos(math.radians(lat)) * math.cos(math.radians(slat)) *
                                        math.cos(math.radians(slon - lon)))))
    text = (f"ISS over {slat:.1f}°{'N' if slat >= 0 else 'S'}, {abs(slon):.1f}°{'E' if slon >= 0 else 'W'} at "
            f"{alt_km:.0f} km, {ground:,.0f} km from you; {'in sunlight' if vis == 'daylight' else 'in Earth’s shadow' if vis == 'eclipsed' else vis}")
    if elev > 0:
        text += f"\nAbove your horizon right now: {elev:.0f}° up, {rng:,.0f} km away"
        spoken = f"The space station is above your horizon right now, {elev:.0f} degrees up."
    else:
        spoken = f"The space station is {ground:,.0f} kilometres away over {abs(slat):.0f} degrees {'north' if slat >= 0 else 'south'}, {abs(slon):.0f} {'east' if slon >= 0 else 'west'}, {alt_km:.0f} kilometres up."
    return text, spoken


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "tonight").lower()
    try:
        lat, lon, place = location(str(p.get("city") or ""))
        start = _day_start(str(p.get("date") or ""))
        if action == "sun":
            text, spoken = sun_report(lat, lon, start, place)
        elif action == "moon":
            text, spoken = moon_report(lat, lon, start)
        elif action == "planet":
            body = str(p.get("body") or "")
            if body.lower() == "moon":
                text, spoken = moon_report(lat, lon, start)
            elif body.lower() == "sun":
                text, spoken = sun_report(lat, lon, start, place)
            else:
                text, spoken = planet_report(body, lat, lon)
        elif action == "iss":
            text, spoken = iss_report(lat, lon)
        else:
            text, spoken = tonight(lat, lon, place, start)
    except ValueError as e:
        return f"Sir, {e}."
    except LookupError as e:
        return f"Sir, {e}."
    except Exception as e:
        return f"Sir, the sky lookup failed: {e}"
    if player is not None:
        try:
            player.show_content("SKY", text)
        except Exception:
            pass
    return spoken
