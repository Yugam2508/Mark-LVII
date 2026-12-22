"""
core/weather.py — real weather, from Open-Meteo (free, no key, no account).

The old weather tool only opened a Google search in the browser. This one answers: what it's like now,
when the rain comes, today / tomorrow / the next few days. The city is the one asked about, else the
user's home city (CONVERSATION & PRESENCE → Home city, or the city in Jarvis's memory).
"""
from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

GEO = "https://geocoding-api.open-meteo.com/v1/search"
API = "https://api.open-meteo.com/v1/forecast"
_cache: dict = {}
# The last answers, kept so an outage still leaves a forecast (it covers four days).
SAVED = Path(__file__).resolve().parent.parent / "config" / "weather_last.json"
SAVED_MAX_AGE_S = 3 * 86400


def _saved() -> dict:
    try:
        d = json.loads(SAVED.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(kind: str, key: str, value) -> None:
    try:
        d = _saved()
        rows = d.setdefault(kind, {})
        rows[key] = {"at": time.time(), "value": value}
        for old in sorted(rows, key=lambda k: rows[k]["at"])[:-5]:
            del rows[old]
        SAVED.parent.mkdir(parents=True, exist_ok=True)
        tmp = SAVED.with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        tmp.replace(SAVED)
    except Exception as e:
        print(f"[Weather] not saved: {e}")


def _recall(kind: str, key: str):
    """(value, saved at) or None. A city stays where it is; a forecast goes stale."""
    row = _saved().get(kind, {}).get(key)
    if not isinstance(row, dict):
        return None
    if kind == "forecast" and time.time() - row.get("at", 0) > SAVED_MAX_AGE_S:
        return None
    return row["value"], row["at"]


def _shift(data: dict) -> dict:
    """A saved forecast re-based on now: earlier days dropped, `current` taken from the hour."""
    d = json.loads(json.dumps(data))
    zone = dt.timezone(dt.timedelta(seconds=int(d.get("utc_offset_seconds") or 0)))
    here = dt.datetime.now(zone)
    today, hour = here.strftime("%Y-%m-%d"), here.strftime("%Y-%m-%dT%H:00")
    days, h = d.get("daily") or {}, d.get("hourly") or {}
    skip = sum(1 for t in days.get("time") or [] if t < today)
    d["daily"] = {k: v[skip:] for k, v in days.items()}
    if not d["daily"].get("time"):
        raise LookupError("the saved forecast is too old")
    if hour in (h.get("time") or []):
        i = h["time"].index(hour)
        temp = h["temperature_2m"][i]
        d["current"] = {"time": hour, "weather_code": h["weather_code"][i], "temperature_2m": temp,
                        "apparent_temperature": temp, "wind_speed_10m": 0}
    return d

WMO = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
    82: "heavy showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorms",
    96: "thunderstorms with hail", 99: "thunderstorms with hail",
}


def words(code) -> str:
    try:
        return WMO.get(int(code), "mixed")
    except (TypeError, ValueError):
        return "mixed"


def home_city() -> str:
    try:
        from memory.config_manager import get_plugin_setting
        c = str(get_plugin_setting("conversation", "home_city", "") or "").strip() or \
            str(get_plugin_setting("daily_briefing", "city", "") or "").strip()
        if c:
            return c
    except Exception:
        pass
    try:
        from memory.memory_manager import load_memory
        ident = load_memory().get("identity", {}) or {}
        for k in ("city", "home_city", "location", "hometown"):
            v = ident.get(k)
            v = v.get("value") if isinstance(v, dict) else v
            if v:
                return str(v).split(",")[0].strip()
    except Exception:
        pass
    return ""


def geocode(city: str) -> dict:
    import requests
    key = ("geo", city.lower())
    if key in _cache:
        return _cache[key]
    try:
        r = requests.get(GEO, params={"name": city, "count": 1, "language": "en", "format": "json"}, timeout=10)
        r.raise_for_status()
    except requests.RequestException:
        old = _recall("geo", city.lower())
        if old:
            return old[0]
        raise
    res = (r.json().get("results") or [])
    if not res:
        raise LookupError(f"no place called {city}")
    g = res[0]
    out = {"lat": g["latitude"], "lon": g["longitude"], "name": g.get("name", city),
           "country": g.get("country", ""), "tz": g.get("timezone", "auto")}
    _cache[key] = out
    _save("geo", city.lower(), out)
    return out


def forecast(lat: float, lon: float) -> dict:
    import requests
    key = ("fc", round(lat, 2), round(lon, 2))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    disk = f"{key[1]},{key[2]}"
    try:
        r = requests.get(API, params={
            "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 4,
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,precipitation",
            "hourly": "temperature_2m,precipitation_probability,weather_code",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
        }, timeout=10)
        r.raise_for_status()
        data = r.json()
    except requests.RequestException:
        old = _recall("forecast", disk)
        if not old:
            raise
        return {**_shift(old[0]), "saved_at": old[1]}
    _cache[key] = (time.time(), data)
    _save("forecast", disk, data)
    return data


def rain_window(data: dict, hours: int = 12) -> str:
    """'rain likely from 15:00 to 18:00' for the next hours, or ''."""
    h = data.get("hourly") or {}
    times, probs = h.get("time") or [], h.get("precipitation_probability") or []
    now = (data.get("current") or {}).get("time", "")
    start = next((i for i, t in enumerate(times) if t >= now), 0)
    wet = [i for i in range(start, min(len(times), start + hours)) if (probs[i] or 0) >= 50]
    if not wet:
        return ""
    end_h = (int(times[wet[-1]][11:13]) + 1) % 24          # the end of the last wet hour
    return f"rain likely from {times[wet[0]][11:16]} until about {end_h:02d}:00 (up to {max(probs[i] for i in wet)}%)"


def report(city: str = "", when: str = "today") -> tuple[str, str]:
    """(place, text) — a short readout for today / tomorrow / week."""
    city = (city or "").strip() or home_city()
    if not city:
        raise LookupError("no city: say which city, or tell me your home city once")
    g = geocode(city)
    d = forecast(g["lat"], g["lon"])
    cur, day = d.get("current") or {}, d.get("daily") or {}
    place = f"{g['name']}, {g['country']}".strip(", ")
    lines = []
    if d.get("saved_at"):
        lines.append("The weather service can't be reached. This forecast was saved on "
                     + time.strftime("%A at %H:%M", time.localtime(d["saved_at"])))

    def day_line(i: int, label: str) -> str:
        return (f"{label}: {words(day['weather_code'][i])}, {round(day['temperature_2m_min'][i])}–"
                f"{round(day['temperature_2m_max'][i])}°C, rain chance {day['precipitation_probability_max'][i]}%")

    w = (when or "today").lower()
    if w in ("now", "today", "", "current"):
        if d.get("saved_at"):
            lines.append(f"Forecast for now: {words(cur.get('weather_code'))}, {round(cur.get('temperature_2m', 0))}°C")
        else:
            lines.append(f"Now: {words(cur.get('weather_code'))}, {round(cur.get('temperature_2m', 0))}°C "
                         f"(feels {round(cur.get('apparent_temperature', 0))}°C), "
                         f"wind {round(cur.get('wind_speed_10m', 0))} km/h")
        rw = rain_window(d)
        lines.append(rw.capitalize() if rw else "No rain expected in the next 12 hours")
        lines.append(day_line(0, "Today"))
        lines.append(f"Sunset {str(day['sunset'][0])[11:16]}")
    elif w == "tomorrow":
        if len(day.get("weather_code") or []) < 2:
            raise RuntimeError("the saved forecast ends today")
        lines.append(day_line(1, "Tomorrow"))
        lines.append(f"Sunrise {str(day['sunrise'][1])[11:16]}, sunset {str(day['sunset'][1])[11:16]}")
    else:
        for i, label in enumerate(("Today", "Tomorrow", "Day after", "Then")):
            if i < len(day.get("weather_code") or []):
                lines.append(day_line(i, label))
    return place, "\n".join(lines)
