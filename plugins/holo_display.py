"""
plugins/holo_display.py — the big screen on this PC, and the holo page for every other one.

    "Show me the big screen" / "put it on the second monitor"     open  (gui/bigscreen.py)
    "Show my tasks on the big screen" / "take the music off it"   open with a panel / hide_panel
    "Close the big screen"                                        close
    "Open the holo page" / "how do I get it on the tablet?"       page / how_to

The holo page is a full-screen, Stark-workshop style situation display in the browser: a slowly
turning wireframe globe whose ring glows GREEN / AMBER / RED with the sitrep
condition, the ranked sitrep down one side, missions with progress bars down the
other, and the PC's vitals ticking along the bottom. Made for a second monitor, a
spare tablet or the TV; it refreshes itself every 30 seconds.

It is served by the phone dashboard (dashboard/server.py) at /holo, with its data
from /api/holo, behind the same login as the phone app. Saying "open the holo
page" opens it on this PC already signed in (a one-time key, like the QR code).
Any other device: open JARVIS's phone page there once, then go to /holo.
"""
from __future__ import annotations

import datetime as dt
import threading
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
        "Jarvis's big screen: a full-screen cinematic display on this PC with a living core and panels for "
        "today, home, running tasks, research and music that come and go by themselves. Open it, move it to "
        "another monitor, bring one panel up or take it away, close it. Use for 'show me the big screen', "
        "'holo mode', 'put it on the other monitor', 'show my tasks on the big screen', 'close the big screen'. "
        "'page' opens the situation board in the browser instead (sitrep, missions, PC vitals); 'how_to' says how "
        "to open that on a tablet or TV. For a spoken status use sitrep."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["open", "close", "hide_panel", "page", "how_to"],
                       "description": "open (default; also moves it or adds a panel), close, hide_panel, page, how_to"},
            "panel": {"type": "STRING", "enum": ["today", "home", "tasks", "research", "music"],
                      "description": "a panel to bring up, or to take away with hide_panel (none = all)"},
            "monitor": {"type": "STRING", "description": "only if they named one: main, second, other, left, right, this"},
        },
        "required": [],
    },
    "tier": "extra",
    "brief": "Big screen: full-screen cinematic display, its panels and monitor; holo page for other screens.",
}


def _big_screen(action: str, panel: str, monitor: str, player) -> str:
    from core import addons
    from core.bigscreen import KINDS
    ui = player or getattr(addons.assistant(), "ui", None)
    win = getattr(ui, "_win", None)
    if win is None or not hasattr(win, "_big_command"):
        return outcome.failed("big_screen", "Jarvis has no window here; the holo page works on any screen (action page)")
    if panel and panel not in KINDS:
        return outcome.failed("big_screen", f"no panel called {panel}; there are {', '.join(KINDS)}")
    box = {"done": threading.Event(), "msg": ""}
    target = f"{monitor.replace('|', ' ')}|{panel}" if action == "open" else panel
    win._display_sig.emit({"open": "big_open", "close": "big_close", "hide_panel": "big_hide"}[action], target, box)
    if not box["done"].wait(5.0):
        return outcome.unverified("big_screen", "the screen didn't answer in time")
    msg = box["msg"]
    if msg.startswith(("no ", "failed", "unknown")):
        return outcome.failed("big_screen", msg)
    return outcome.done("big_screen", result=msg)


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        p = parameters if isinstance(parameters, dict) else {}
        action = str(p.get("action") or "open").lower()
        if action in ("open", "close", "hide_panel"):
            return _big_screen(action, str(p.get("panel") or "").lower(), str(p.get("monitor") or ""), player)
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
