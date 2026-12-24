"""
plugins/hub.py — one PC as the always-on hub, the others as clients.

    "This PC is my hub" / "stop being the hub"     enable / disable
    "Hub status"                                   on the hub: who is linked and what is missing
                                                   on another PC: which one is the hub, is it up
    "Open the hub"                                 on another PC: the hub's page in the browser
    "Open the home dashboard"                      the house and Jarvis's health on one page, on any PC
                                                   (AC, remotes, routines, adding AC codes); /home elsewhere

Hub mode is the decision to run Jarvis on one PC that is simply left on (docs/HUB.md): it never sleeps
while plugged in, closing the window keeps it in the tray, a scheduled task restarts it if it dies,
background agents run there and nowhere else, and phone and laptop reach it over Tailscale. It
cannot start a PC that is off, so Jarvis says what is missing instead of pretending. hub-setup.ps1
does the Windows side in one go.
"""
from __future__ import annotations

import threading
import time

from core import addons, hub_check, hub_role, outcome

_started = time.time()


def startup_check(ui) -> None:
    """At launch, in hub mode, say what still stops this PC from being a hub."""
    if hub_role.flag() and hub_role.other():
        ui.write_log(f"SYS: '{hub_role.other().get('name')}' is the hub now, so hub mode is resting here. "
                     "Say \"this PC is my hub\" to move it back.")
        return
    if not hub_role.is_hub():
        return

    def look():
        time.sleep(30)                 # Tailscale and the restart task come up after sign-in
        try:
            found = hub_check.problems()
        except Exception as e:
            print(f"[Hub] check skipped: {e}")
            return
        if found:
            ui.write_log("SYS: Hub mode is on, but " + "; ".join(f"{w} ({fix})" for w, fix in found) + ".")
    threading.Thread(target=look, name="hub-check", daemon=True).start()


def _left_to_do() -> str:
    return "; ".join(f"{w}: {fix}" for w, fix in hub_check.problems()) or "nothing"


def _set(on: bool) -> str:
    if on and hub_role.other():                        # the home comes along, and the other one stops
        from core.home import move
        ok, text = move.take(anyway=not hub_role.reachable(refresh=True))
        return (outcome.done("hub_mode", enabled=True, moved=text, still_needed=_left_to_do()) if ok else
                outcome.failed("hub_mode", text))
    hub_role.set_hub(on)
    return outcome.done("hub_mode", enabled=on, still_needed=_left_to_do() if on else "nothing")


def _status() -> str:
    client_of = hub_role.other()
    if client_of:
        up = hub_role.reachable(refresh=True)
        return outcome.done("hub_status", this_pc="client", hub=client_of.get("name") or "another PC",
                            hub_reachable=up, hub_address=client_of.get("ip") or client_of.get("lan"),
                            background_agents="run on the hub" if up else
                            "the hub does not answer: check that it is on and Tailscale is connected")
    from core import keepawake, tailnet
    d = getattr(addons.assistant(), "_dashboard", None)
    phones = [p.get("name", "phone") for p in (getattr(d, "_phones", {}) or {}).values()]
    ts = tailnet.status()
    hub = hub_role.is_hub()
    return outcome.done(
        "hub_status", this_pc="hub" if hub else "not a hub (say 'this PC is my hub')",
        holding_awake=keepawake.wanted(), phones_linked=", ".join(phones) or "none",
        tailscale=("running at " + ts["ip"]) if ts.get("running") and ts.get("ip") else "not running",
        up_minutes=int((time.time() - _started) / 60), dashboard="running" if d is not None else "off",
        still_needed=_left_to_do() if hub else None)


def _open() -> str:
    r = hub_role.other()
    if not r:
        return outcome.failed("hub_open", "this PC is the hub itself" if hub_role.is_hub() else
                              "no hub is set up yet; on the PC that stays on, say 'this PC is my hub'")
    if not hub_role.reachable(refresh=True):
        return outcome.failed("hub_open", f"{r.get('name') or 'the hub'} doesn't answer; check that it is on "
                              "and that Tailscale is connected on both computers")
    import webbrowser
    url = r.get("url") or f"http://{r.get('ip') or r.get('lan')}:{hub_role.PORT}"
    if not webbrowser.open(url):
        return outcome.failed("hub_open", f"no browser opened; the address is {url}")
    return outcome.done("hub_open", hub=r.get("name"), address=url)


def _dashboard_page() -> str:
    d = getattr(addons.assistant(), "_dashboard", None)
    if d is None:
        return outcome.failed("home_dashboard", "the phone page isn't running, and the dashboard is part of it; "
                              "start Jarvis normally and try again")
    import webbrowser
    base = d.get_url()
    if not webbrowser.open(f"{base}/auto-login?key={d.new_key(300)}&next=home"):
        return outcome.failed("home_dashboard", f"no browser opened; the address is {base}/home")
    return outcome.unverified("home_dashboard", "asked the browser to open it; can't see the screen",
                              address=f"{base}/home", note="on a tablet: scan the Remote Control code once, then "
                              "open this address")


PLUGIN = {
    "name": "hub",
    "description": (
        "The always-on hub PC that the phone and the other computers connect to. enable/disable: make THIS "
        "PC the hub or stop. status: is this the hub or a client, is the hub reachable, which phones are "
        "linked, what still needs setting up. open: from another PC, open the hub's page in the browser. "
        "dashboard: open the home dashboard here (AC, remotes, routines, devices, adding AC codes, and "
        "Jarvis's own health on one page). "
        "Use for 'open the home dashboard', 'show me the house', 'let me add AC codes', 'this PC is my hub', 'hub status', 'is my desktop's Jarvis up', 'open the hub', "
        "'is my phone connected', 'why can't my phone reach you'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {"action": {"type": "STRING", "enum": ["status", "enable", "disable", "open", "dashboard"]}},
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Hub: the always-on PC; status, enable, open it from another PC, or open the home dashboard.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status")
    try:
        if action in ("enable", "disable"):
            return _set(action == "enable")
        if action == "dashboard":
            return _dashboard_page()
        return _open() if action == "open" else _status()
    except Exception as e:
        return outcome.failed("hub", str(e)[:160])
