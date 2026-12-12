"""
plugins/holo_display.py — "Put it on the holo display." / "Show me the situation board."

A full-screen, Stark-workshop style situation display in the browser: a slowly
turning wireframe globe whose ring glows GREEN / AMBER / RED with the sitrep
condition, the ranked sitrep down one side, missions with progress bars down the
other, and the PC's vitals ticking along the bottom. Made for a second monitor, a
spare tablet or the TV; it refreshes itself every 30 seconds.

It is served by the phone dashboard (dashboard/server.py) at /holo, with its data
from /api/holo, behind the same login as the phone app. Saying "open the holo
display" opens it on this PC already signed in (a one-time key, like the QR code).
Any other device: open JARVIS's phone page there once, then go to /holo.
"""
from __future__ import annotations

import datetime as dt
import webbrowser

from core import outcome


def _missions() -> list[dict]:
    from plugins import mission_control as mc
    today = mc._now().date()
    out = []
    for m in mc._load()["missions"]:
        if m["status"] != "active":
            continue
        d, n = mc._progress(m)
        out.append({"codename": m["codename"], "goal": m["goal"], "done": d, "total": n,
                    "left": mc._days_left(m, today),
                    "objectives": [{"text": o["text"], "who": o["who"], "status": o["status"]}
                                   for o in m["objectives"]][:7]})
    return out[:4]


def _vitals() -> dict:
    import os
    import shutil

    import psutil
    root = os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/"
    du = shutil.disk_usage(root)
    b = psutil.sensors_battery()
    return {"cpu": round(psutil.cpu_percent(interval=0.2)), "mem": round(psutil.virtual_memory().percent),
            "disk_free": round(du.free / du.total * 100),
            "battery": None if b is None else round(b.percent), "plugged": None if b is None else b.power_plugged}


def snapshot() -> dict:
    """Everything the /holo page draws. Each part is optional."""
    out: dict = {"time": dt.datetime.now().isoformat(timespec="seconds"), "condition": "GREEN",
                 "items": [], "missions": [], "vitals": {}, "note": "", "mark": ""}
    try:
        from plugins import sitrep
        s = sitrep.snapshot(timeout=5.0)
        out["condition"], out["items"] = s["condition"], s["items"]
    except Exception as e:
        out["note"] = f"sitrep unavailable: {e}"
    for key, fn in (("missions", _missions), ("vitals", _vitals)):
        try:
            out[key] = fn()
        except Exception as e:
            print(f"[holo] {key}: {e}")
    try:
        from plugins import interjections
        out["note"] = out["note"] or interjections.summary_line()
    except Exception:
        pass
    try:
        from core import edition
        out["mark"] = f"MARK {edition.MARK}"
    except Exception:
        pass
    return out


def _dashboard():
    from core import addons
    return getattr(addons.assistant(), "_dashboard", None)


def local_link() -> str:
    """A one-time sign-in link that lands on /holo, or '' when the dashboard is not running."""
    d = _dashboard()
    if d is None:
        return ""
    return f"{d.get_url()}/auto-login?key={d.new_key(300)}&next=holo"


PLUGIN = {
    "name": "holo_display",
    "description": (
        "Opens the holographic situation display (a full-screen browser board: glowing globe, sitrep, "
        "missions, PC vitals) on this PC, or says how to open it on another screen. Use for 'open the holo "
        "display', 'put it on the big screen', 'show the situation board', 'holo mode'. For a spoken "
        "status use sitrep instead."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["open", "how_to"],
                       "description": "open here (default) or explain how to open it on another device"},
        },
        "required": [],
    },
    "tier": "extra",
    "brief": "Holographic situation board in the browser (/holo): open here or how-to for other screens.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        p = parameters if isinstance(parameters, dict) else {}
        action = str(p.get("action") or "open").lower()
        d = _dashboard()
        if d is None:
            return outcome.failed("holo_display", "the phone dashboard server is not running, and the holo "
                                  "display is served by it — start JARVIS normally (not headless) and try again")
        base = d.get_url()
        if action == "how_to":
            return outcome.done("holo_display_how_to", address=f"{base}/holo",
                                note="on another device, sign in once with the Remote Control QR code, "
                                     "then open the address")
        link = local_link()
        if not webbrowser.open(link):
            return outcome.failed("holo_display", "no browser would open", address=f"{base}/holo")
        return outcome.unverified("holo_display_open", "asked the browser to open it; can't see the screen",
                                  address=f"{base}/holo")
    except Exception as e:
        return outcome.failed("holo_display", str(e)[:150])
