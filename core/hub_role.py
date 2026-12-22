"""
core/hub_role.py — which of your computers is the hub, and is it reachable from here?

Hub mode itself is a switch on ONE computer (keepawake.hub_mode). For the others to act as clients
they need to know who the hub is, so the hub writes a small record — its name, Tailscale address and
the address of its phone page — into the settings that device sync shares. The record's name
contains "private", so device sync only ever sends it encrypted.

    is_hub()              this computer is the hub
    other()               the record of the hub when it is another computer, else {}
    reachable()           does that hub answer right now? (cached for five minutes)
    background_here(d)    should background agents (price watches, deadline prep, digests) run here?
                          The hub does them. A client does them only while the hub can't be reached,
                          and then only if it would have without a hub (`d`).
"""
from __future__ import annotations

import platform
import secrets
import socket
import threading
import time

NAMESPACE = "hub"
KEY = "private_record"
LINK_KEY = "private_link_key"  # what the other computers prove themselves with (core/home/link.py)
PORT = 8000                   # dashboard/server.py: answers on http, directly or as the redirect
PROBE_SECONDS = 300.0
_probe: dict = {"at": 0.0, "ok": False, "machine": ""}
_lock = threading.Lock()
_started = False


def machine() -> str:
    return (platform.node() or "pc").strip().lower()


def record() -> dict:
    try:
        from memory.config_manager import get_plugin_setting
        r = get_plugin_setting(NAMESPACE, KEY, {})
        return dict(r) if isinstance(r, dict) and r.get("machine") else {}
    except Exception:
        return {}


def flag() -> bool:
    """The hub-mode switch on this computer, whatever the others say."""
    try:
        from memory.config_manager import get_plugin_setting
        return bool(get_plugin_setting("conversation", "hub_mode", False))
    except Exception:
        return False


def is_hub() -> bool:
    if not flag():
        return False
    r = record()
    return not r or r["machine"] == machine()


def other() -> dict:
    r = record()
    return r if r and r["machine"] != machine() else {}


def link_key() -> str:
    try:
        from memory.config_manager import get_plugin_setting
        return str(get_plugin_setting(NAMESPACE, LINK_KEY, "") or "")
    except Exception:
        return ""


def _describe(url: str = "") -> dict:
    from core import tailnet
    s = tailnet.status()
    try:
        from plugins import device_link
        name = device_link.me()
    except Exception:
        name = "desktop"
    lan = ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as k:
            k.connect(("10.255.255.255", 1))          # sends nothing; it only picks the route
            lan = k.getsockname()[0]
    except OSError:
        pass
    ip = s["ip"] if s.get("running") else ""
    return {"machine": machine(), "name": name, "ip": ip, "lan": lan,
            "url": url or (f"http://{ip or lan}:{PORT}" if ip or lan else "")}


def publish(url: str = "") -> dict:
    """This computer is the hub: tell the others where it is. Writes only when something changed."""
    from memory.config_manager import save_plugin_config
    new, old = _describe(url), record()
    if old.get("machine") == new["machine"] and old.get("ip") and not new["ip"]:
        new = old                  # Tailscale is reconnecting; the last address is still right
    if new != old:
        save_plugin_config(NAMESPACE, {KEY: new})
    if not link_key():
        save_plugin_config(NAMESPACE, {LINK_KEY: secrets.token_urlsafe(32)})
    return new


def retire() -> None:
    """This computer stops being the hub (a record naming another computer is left alone)."""
    if record().get("machine") == machine():
        from memory.config_manager import save_plugin_config
        save_plugin_config(NAMESPACE, {KEY: {}})


def _answers(r: dict, timeout: float = 1.5) -> bool:
    for addr in (r.get("ip"), r.get("lan")):
        if not addr:
            continue
        try:
            socket.create_connection((addr, PORT), timeout=timeout).close()
            return True
        except OSError:
            pass
    return False


def reachable(refresh: bool = False) -> bool:
    r = other()
    if not r:
        return False
    with _lock:
        if refresh or _probe["machine"] != r["machine"] or time.monotonic() - _probe["at"] > PROBE_SECONDS:
            _probe.update(ok=_answers(r), at=time.monotonic(), machine=r["machine"])
        return _probe["ok"]


def mark_down() -> None:
    """Someone just tried the hub and got nothing: reachable() is False until the next probe."""
    with _lock:
        _probe.update(ok=False, at=time.monotonic(), machine=other().get("machine", ""))


def background_here(default: bool) -> bool:
    if is_hub():
        return True
    if other() and reachable():
        return False
    return default


def _loop(url_fn) -> None:
    from core import hub_care
    time.sleep(15)                 # Tailscale and the network come up after sign-in
    if is_hub():
        try:
            hub_care.look_back()   # how long was it away, and what does that leave to do
        except Exception as e:
            print(f"[Hub] looking back: {e}")
    while True:
        try:
            if is_hub():
                publish(url_fn() if url_fn else "")
            elif other():
                hub_care.hub_answered(reachable(refresh=True), str(other().get("name") or ""))
        except Exception as e:
            print(f"[Hub] {e}")
        time.sleep(PROBE_SECONDS)


def start(url_fn=None) -> None:
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, args=(url_fn,), name="hub-role", daemon=True).start()


def set_hub(on: bool) -> None:
    """Hub mode on or off for this computer, and tell the others."""
    from memory.config_manager import get_plugin_setting, save_plugin_config
    save_plugin_config("conversation", {"hub_mode": on})
    if not on:
        retire()
        return
    # "home wi-fi" would keep the phone link off Tailscale, so it would stop at the front door.
    if get_plugin_setting("phone_link", "phone_link", "auto") == "home wi-fi":
        save_plugin_config("phone_link", {"phone_link": "auto"})
    publish()


if __name__ == "__main__":              # python -m core.hub_role on | off | status  (hub-setup.ps1)
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import os
    os.environ.setdefault("JARVIS_SYNC_NO_THREAD", "1")
    from core import hub_role as _me     # the module everything else sees, not this __main__ copy
    word = sys.argv[1].lower() if len(sys.argv) > 1 else "status"
    if word in ("on", "off"):
        _me.set_hub(word == "on")
    if _me.is_hub():
        print("This computer is the hub.")
    elif _me.other():
        print(f"The hub is '{_me.other().get('name')}' "
              + ("and it answers." if _me.reachable(refresh=True) else "but it does not answer right now."))
    else:
        print("No hub is set up.")
