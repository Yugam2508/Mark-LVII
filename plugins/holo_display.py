"""
plugins/holo_display.py — the big screen on this PC, and the holo page for every other one.

    "Show me the big screen" / "put it on the second monitor"     open  (gui/bigscreen.py)
    "Show my tasks on the big screen" / "take the music off it"   open with a panel / hide_panel
    "Close the big screen"                                        close
    "Brief me on the big screen" / "present the research brief"   present (core/bigscreen_show.py)
    "Show me the way to the airport" / "page 4" / "the chart"     show    (core/bigscreen_pictures.py)
    "Next" / "go back" / "tell me more about that" / "go on"      next / back / more / go_on
    "Take that down"                                              stop_showing
    "Go to the room view" / "do that by itself when I'm away"     room / room_auto (core/room_display.py)
    "Put my last photo on the big screen"                         show, picture=phone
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
        "Jarvis's big screen, a full-screen display on this PC: open it, present a briefing on it, show a chart, map, "
        "paper page or photo full size. Use for 'show me the big screen', 'put it on the other monitor', 'show my tasks on the "
        "big screen', 'close the big screen'. present: talk through the day, the research brief, a mission or the situation as "
        "scenes ('brief me on the big screen'). show: one picture full size ('show me a map of ...', 'put that chart up'), when "
        "the big screen is open or they ask for it there. While something is shown: next, back ('go back'), more ('tell me "
        "more about that'), go_on (after a stop), stop_showing ('take that down'). "
        "room: the calm view with only time, weather, what's next and the home, now. room_auto: on or off whether that comes "
        "up by itself when nobody uses the PC ('use it as a room display when I'm away'). "
        "'page' opens the situation board in the browser instead (sitrep, missions, PC vitals); 'how_to' says how "
        "to open that on a tablet or TV. For a spoken status use sitrep."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["open", "close", "hide_panel", "present", "show", "next", "back", "more",
                                                  "go_on", "stop_showing", "room", "room_auto", "page", "how_to"],
                       "description": "open is the default; it also moves the screen or adds a panel"},
            "about": {"type": "STRING", "description": "present: day (default), research, situation, mission, or a mission's name. "
                      "show: what to show, e.g. 'home to the airport', 'page 4', 'Nvidia this year', 'my photo of the harbour'"},
            "picture": {"type": "STRING", "enum": ["chart", "map", "page", "photo", "phone"],
                        "description": "show: which kind; phone = the picture just sent from the phone, or its newest photo"},
            "private": {"type": "BOOLEAN", "description": "true ONLY if they asked to see names, messages or money on it"},
            "on": {"type": "BOOLEAN", "description": "room_auto: true or false"},
            "minutes": {"type": "INTEGER", "description": "room_auto: idle minutes before it comes up, only if they said how many"},
            "panel": {"type": "STRING", "enum": ["today", "home", "tasks", "research", "music"],
                      "description": "a panel to bring up, or to take away with hide_panel (none = all)"},
            "monitor": {"type": "STRING", "description": "only if they named one: main, second, other, left, right, this"},
        },
        "required": [],
    },
    "tier": "extra",
    "brief": "Big screen: present briefings, show charts, maps, pages and photos full size, its panels and monitor.",
}


NO_WINDOW = "Jarvis has no window here; the holo page works on any screen (action page)"
SHOW_STEPS = ("next", "back", "more", "go_on", "stop_showing")


def _window(player):
    from core import addons
    ui = player or getattr(addons.assistant(), "ui", None)
    win = getattr(ui, "_win", None)
    return win if hasattr(win, "_big_command") else None


def _ask_window(win, command: str, target: str, **given) -> dict:
    box = {"done": threading.Event(), "msg": "", **given}
    win._display_sig.emit(command, target, box)
    if not box["done"].wait(5.0):
        box["msg"] = "failed: the screen didn't answer in time"
    return box


def _scenes(about: str, private: bool) -> list[dict]:
    from core import bigscreen_show as show
    word = about.strip().lower().removeprefix("the ").removeprefix("my ")
    if word in ("", "day", "today", "briefing", "daily briefing", "morning briefing"):
        return show.day(private)
    if word in ("research", "research brief", "papers", "markets"):
        return show.research(private)
    if word in ("situation", "sitrep", "status"):
        return show.situation(private)
    return show.mission("" if word in ("mission", "missions") else about, private)


def _present(p: dict, player) -> str:
    win = _window(player)
    if win is None:
        return outcome.failed("big_screen", NO_WINDOW)
    about, private = str(p.get("about") or ""), p.get("private") is True
    if str(p.get("action")) == "show":
        from core import bigscreen_pictures
        found = bigscreen_pictures.find(str(p.get("picture") or "").lower(), about, private)
        if "error" in found:
            return outcome.failed("big_screen_show", "see below") + "\n" + outcome.untrusted("picture", found["error"])
        scenes = [found["scene"]]
    else:
        scenes = _scenes(about, private)
    msg = _ask_window(win, "big_present", about, scenes=scenes)["msg"]
    if msg.startswith(("no ", "failed", "unknown")):
        return outcome.failed("big_screen", msg)
    from core.bigscreen_present import narration
    return outcome.done("big_screen_present", parts=len(scenes)) + "\n" + narration(scenes)


def _step(action: str, player) -> str:
    win = _window(player)
    if win is None:
        return outcome.failed("big_screen", NO_WINDOW)
    box = _ask_window(win, "big_scene", action)
    show = box.get("show")
    if not show or not show["scenes"]:
        return outcome.failed("big_screen", "nothing is being shown on the big screen")
    from core.bigscreen_present import detail, narration
    if action == "stop_showing":
        return outcome.done("big_screen", result="taken down", note="a word is enough")
    if not show["moved"]:
        return outcome.failed("big_screen", "that was the last part" if action == "next" else "this is the first part")
    if action == "more":
        return outcome.done("big_screen_more") + "\n" + detail(show["scenes"][show["index"]])
    return outcome.done(f"big_screen_{action}") + "\n" + narration(show["scenes"], show["index"])


def _big_screen(action: str, panel: str, monitor: str, player) -> str:
    from core.bigscreen import KINDS
    win = _window(player)
    if win is None:
        return outcome.failed("big_screen", NO_WINDOW)
    if panel and panel not in KINDS:
        return outcome.failed("big_screen", f"no panel called {panel}; there are {', '.join(KINDS)}")
    target = f"{monitor.replace('|', ' ')}|{panel}" if action == "open" else panel
    msg = _ask_window(win, {"open": "big_open", "close": "big_close", "hide_panel": "big_hide"}[action], target)["msg"]
    if msg.startswith(("no ", "failed", "unknown")):
        return outcome.failed("big_screen", msg)
    return outcome.done("big_screen", result=msg)


def _room(action: str, p: dict, player) -> str:
    win = _window(player)
    if win is None:
        return outcome.failed("big_screen", NO_WINDOW)
    if action == "room":
        msg = _ask_window(win, "big_room", "")["msg"]
        return outcome.failed("big_screen", msg) if msg.startswith(("no ", "failed", "unknown")) else \
            outcome.done("big_screen", result=msg, note="a word is enough")
    from core import room_display
    if not isinstance(p.get("on"), bool):
        s = room_display.settings()
        return outcome.done("room_display", on=s["on"], minutes=s["minutes"])
    s = room_display.save(p["on"], p.get("minutes"))
    if not s["on"]:
        return outcome.done("room_display", on=False)
    if room_display.idle() is None:
        return outcome.unverified("room_display", "saved, but it can't tell when this computer is idle; that works on Windows only")
    return outcome.done("room_display", on=True, minutes=s["minutes"], tell_them="it opens by itself after that many idle minutes, not on battery "
                        "or during calls, videos and games; meanwhile the monitor stays on, so this PC doesn't lock itself by the monitor "
                        "going dark; any key or the mouse closes it")


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        p = parameters if isinstance(parameters, dict) else {}
        action = str(p.get("action") or "open").lower()
        if action in ("open", "close", "hide_panel"):
            return _big_screen(action, str(p.get("panel") or "").lower(), str(p.get("monitor") or ""), player)
        if action in ("present", "show"):
            return _present(p, player)
        if action in ("room", "room_auto"):
            return _room(action, p, player)
        if action in SHOW_STEPS:
            return _step(action, player)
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
