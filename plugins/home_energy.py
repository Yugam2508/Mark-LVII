"""
plugins/home_energy.py — what is using electricity, from smart plugs and meters in Home Assistant.

    "What's using power right now?"                    action=now
    "How much did the PC plug use this week?"          action=usage target="pc plug" period=week
    "What used the most electricity this month?"       action=top period=month
    "What's on standby?"                               action=standby

Any Home Assistant sensor with device_class power (watts, e.g. a Tapo P110 or Shelly plug) or energy
(kWh meters) counts. For a power sensor the usage is the area under its curve from Home Assistant's
history; for an energy meter it is the rise of the meter (resets are handled). Cost uses the price set in
⚙ → PLUGIN SETTINGS → AC COMFORT, so there is one price for the whole house.

The AC is hard-wired, so it isn't on a plug: its estimate comes from ac_comfort and is added to "top" as
"AC (estimate)".
"""
from __future__ import annotations

import datetime as dt

from core import outcome

STANDBY_W = (0.5, 15.0)


def _states() -> list[dict]:
    from plugins.home_assistant import _api
    return _api("GET", "/states") or []


def meters(states: list[dict]) -> list[dict]:
    """Power and energy sensors. Each: {entity_id, name, kind ('power'|'energy'), value (W or kWh)}."""
    out = []
    for s in states:
        eid = s.get("entity_id", "")
        a = s.get("attributes", {}) or {}
        dc = a.get("device_class")
        if not eid.startswith("sensor.") or dc not in ("power", "energy"):
            continue
        try:
            v = float(s.get("state"))
        except (TypeError, ValueError):
            continue
        unit = str(a.get("unit_of_measurement") or "").lower()
        if dc == "power" and unit == "kw":
            v *= 1000
        if dc == "energy" and unit == "wh":
            v /= 1000
        out.append({"entity_id": eid, "name": a.get("friendly_name") or eid, "kind": dc, "value": v})
    return out


def integrate_power(points: list[tuple[dt.datetime, float]], start: dt.datetime, end: dt.datetime) -> float:
    """kWh from a step series of watts (each value holds until the next)."""
    kwh = 0.0
    pts = sorted(points)
    for i, (t, w) in enumerate(pts):
        a = max(t, start)
        b = min(pts[i + 1][0] if i + 1 < len(pts) else end, end)
        if b > a:
            kwh += w * (b - a).total_seconds() / 3600 / 1000
    return kwh


def meter_rise(values: list[float]) -> float:
    """kWh used from a cumulative meter series, ignoring resets (a drop starts counting again)."""
    used = 0.0
    for a, b in zip(values, values[1:]):
        if b >= a:
            used += b - a
        else:
            used += b if b < a * 0.5 else 0.0     # reset to ~0 counts what came after; small dips are noise
    return used


def _history(eids: list[str], start: dt.datetime, end: dt.datetime) -> dict[str, list[tuple[dt.datetime, float]]]:
    from plugins.home_assistant import _api
    path = (f"/history/period/{start.astimezone().isoformat()}?filter_entity_id={','.join(eids)}"
            f"&end_time={end.astimezone().isoformat()}&minimal_response&no_attributes")
    data = _api("GET", path.replace("+", "%2B")) or []
    out: dict = {}
    for series in data:
        if not series:
            continue
        eid = series[0].get("entity_id")
        pts = []
        for p in series:
            try:
                t = dt.datetime.fromisoformat(str(p.get("last_changed")).replace("Z", "+00:00"))
                pts.append((t, float(p.get("state"))))
            except (TypeError, ValueError):
                continue
        if eid:
            out[eid] = pts
    return out


def usage(ms: list[dict], start: dt.datetime, end: dt.datetime, history=None) -> dict[str, float]:
    """kWh per meter over the period."""
    if not ms:
        return {}
    hist = (history or _history)([m["entity_id"] for m in ms], start, end)
    out = {}
    for m in ms:
        pts = hist.get(m["entity_id"]) or []
        if not pts:
            continue
        if m["kind"] == "power":
            out[m["entity_id"]] = integrate_power(pts, start, end)
        else:
            out[m["entity_id"]] = meter_rise([v for _, v in sorted(pts)])
    return out


def _price() -> tuple[float, str]:
    try:
        from plugins.ac_comfort import setting
        return float(setting("tariff")), str(setting("currency"))
    except Exception:
        return 0.3116, "S$"


def _period(name: str):
    from core.home.ac_state import period
    s, e, label = period(name or "week")
    tz = dt.datetime.now().astimezone().tzinfo
    return s.replace(tzinfo=tz), e.replace(tzinfo=tz), label


def _pick(ms: list[dict], target: str) -> list[dict]:
    t = (target or "").lower().strip()
    hits = [m for m in ms if t and (t in m["name"].lower() or t in m["entity_id"])]
    if not hits:
        return []
    names = {m["name"].lower().replace(" power", "").replace(" energy", "").strip() for m in hits}
    if len(names) > 1:
        return []
    return sorted(hits, key=lambda m: m["kind"] != "energy")[:1]        # prefer the meter


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "now").lower()
    try:
        ms = meters(_states())
        if not ms:
            return outcome.failed("home energy", "no power or energy sensors in Home Assistant (a smart plug with "
                                  "energy monitoring, such as a Tapo P110 or Shelly Plug, adds one)")
        price, cur = _price()
        if action in ("now", "standby"):
            power = sorted((m for m in ms if m["kind"] == "power"), key=lambda m: -m["value"])
            if action == "standby":
                power = [m for m in power if STANDBY_W[0] <= m["value"] <= STANDBY_W[1]]
            total = sum(m["value"] for m in power)
            lines = [f"{m['name']}: {m['value']:.0f} W" for m in power]
            if player and lines:
                player.show_content("POWER NOW" if action == "now" else "ON STANDBY", "\n".join(lines))
            facts = {"total_w": round(total), "devices": len(power)}
            if action == "standby":
                facts["per_year"] = f"{cur}{total * 8760 / 1000 * price:.0f}"
            return outcome.done("power " + action, **facts) + "\n" + outcome.untrusted("home", "\n".join(lines[:12]))

        start, end, label = _period(p.get("period") or "week")
        if action == "usage":
            pick = _pick(ms, p.get("target") or "")
            if not pick:
                return outcome.ask("energy usage", "Which device? I know: " +
                                   ", ".join(sorted({m["name"] for m in ms}))[:300])
            u = usage(pick, start, end)
            kwh = u.get(pick[0]["entity_id"])
            if kwh is None:
                return outcome.failed("energy usage", "Home Assistant has no history for it in that period")
            return outcome.done("energy usage", device=pick[0]["name"], period=label, kwh=round(kwh, 2),
                                cost=f"{cur}{kwh * price:.2f}")

        if action == "top":
            # one sensor per device: energy meters when a device has both
            seen, chosen = set(), []
            for m in sorted(ms, key=lambda m: m["kind"] != "energy"):
                base = m["name"].lower().replace(" power", "").replace(" energy", "").strip()
                if base not in seen:
                    seen.add(base)
                    chosen.append(m)
            u = usage(chosen, start, end)
            rows = [(next(m["name"] for m in chosen if m["entity_id"] == e), k) for e, k in u.items()]
            try:
                from core.home import ac_state
                from plugins.ac_comfort import setting
                e = ac_state.energy(start.replace(tzinfo=None), end.replace(tzinfo=None), setting("power_kw"), price)
                if e["kwh"]:
                    rows.append(("AC (estimate)", e["kwh"]))
            except Exception:
                pass
            rows.sort(key=lambda r: -r[1])
            lines = [f"{n}: {k:.1f} kWh, {cur}{k * price:.2f}" for n, k in rows]
            if player and lines:
                player.show_content(f"ELECTRICITY — {label.upper()}", "\n".join(lines))
            total = sum(k for _, k in rows)
            return outcome.done("energy top", period=label, total_kwh=round(total, 1),
                                total_cost=f"{cur}{total * price:.2f}") + "\n" + \
                outcome.untrusted("home", "\n".join(lines[:10]))
        return outcome.failed("home_energy", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"home_energy {action}", str(e)[:160])


PLUGIN = {
    "name": "home_energy",
    "description": (
        "Electricity use from smart plugs and meters in Home Assistant: what is using power now, how much a "
        "device used over a period and what it cost, which devices used the most (with the AC's estimate), "
        "and what is wasting power on standby. For the AC alone use ac_comfort action=energy."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["now", "usage", "top", "standby"]},
            "target": {"type": "STRING", "description": "usage: device name"},
            "period": {"type": "STRING", "description": "today, yesterday, week, last_week, month, last_month, year"},
        },
        "required": ["action"],
    },
}
