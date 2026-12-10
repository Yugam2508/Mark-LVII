"""
plugins/net_sentry.py — "who's on my Wi-Fi?", and a heads-up when a device JARVIS has never seen joins.

    "Who's on my Wi-Fi?" / "scan the network"        action=scan
    "That one's Mum's iPad" / "name .23 the printer"  action=name   device=192.168.1.23 name="printer"
    "Watch the network" / "stop watching it"         action=watch on / off
    "Forget the printer"                             action=forget  device=printer

How it looks: a tiny UDP packet to every address on this PC's own /24 network
makes the router answer who has each address, then Windows' ARP table (`arp -a`)
lists them with their hardware (MAC) addresses. Names come from the network
(reverse DNS / NetBIOS where the router offers it) or from what you call them.
Nothing is probed beyond that: no port scans, nothing sent outside the home
network.

The first scan learns what's normal. After that, a MAC address never seen
before is flagged NEW, and with watch on (every 10 minutes, on the PC that
runs it) JARVIS tells you — on your phone too if you're away. Phones and
laptops often use a random "private" MAC per network; those are marked as such,
because one may simply be a known phone with a new address.

Known devices are kept per PC in config/net_devices.json.
"""
from __future__ import annotations

import ipaddress
import json
import re
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from core import outcome

WINDOWS = sys.platform.startswith("win")
WATCH_EVERY_S = 600
_lock = threading.Lock()
_watch_stop: threading.Event | None = None


def _file():
    from memory.config_manager import CONFIG_DIR
    return CONFIG_DIR / "net_devices.json"


def load() -> dict:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except Exception:
        return {"devices": {}, "watch": False}


def save(data: dict) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(f)


_ARP_LINE = re.compile(r"^\s*(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F]{2}(?:[-:][0-9a-fA-F]{2}){5})\s+(\w+)", re.M)


def parse_arp(out: str, network: ipaddress.IPv4Network | None = None) -> dict[str, str]:
    """`arp -a` text -> {mac (aa:bb:..): ip}, own network only, no broadcast/multicast entries."""
    found: dict[str, str] = {}
    for ip, mac, _kind in _ARP_LINE.findall(out or ""):
        mac = mac.lower().replace("-", ":")
        addr = ipaddress.ip_address(ip)
        if mac in ("ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00") or addr.is_multicast or ip.endswith(".255"):
            continue
        if network is not None and addr not in network:
            continue
        found[mac] = ip
    return found


def private_mac(mac: str) -> bool:
    """A randomised ('private Wi-Fi address') MAC sets the locally-administered bit."""
    try:
        return bool(int(mac.split(":")[0], 16) & 0x02)
    except ValueError:
        return False


def diff(seen: dict[str, str], known: dict) -> list[str]:
    """MACs in this scan never seen before."""
    return [m for m in seen if m not in known]


def _local_network() -> tuple[str, ipaddress.IPv4Network]:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))               # TEST-NET: nothing is sent, it only picks the route
        ip = s.getsockname()[0]
    finally:
        s.close()
    return ip, ipaddress.ip_network(f"{ip}/24", strict=False)


def _poke(network: ipaddress.IPv4Network) -> None:
    """One UDP packet to each address so the ARP table fills in."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for host in network.hosts():
            try:
                s.sendto(b"", (str(host), 9))
            except OSError:
                pass
    finally:
        s.close()


def _name_of(ip: str) -> str:
    try:
        return socket.gethostbyaddr(ip)[0].split(".")[0]
    except Exception:
        return ""


def scan() -> tuple[str, dict[str, dict]]:
    """(this PC's ip, {mac: {'ip','host'}})."""
    my_ip, net = _local_network()
    _poke(net)
    time.sleep(2.0)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = subprocess.run(["arp", "-a"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=20, creationflags=flags)
    seen = parse_arp(r.stdout, net)
    old = socket.getdefaulttimeout()
    socket.setdefaulttimeout(1.5)
    try:
        with ThreadPoolExecutor(16) as ex:
            hosts = dict(zip(seen, ex.map(_name_of, seen.values())))
    finally:
        socket.setdefaulttimeout(old)
    return my_ip, {m: {"ip": ip, "host": hosts.get(m, "")} for m, ip in seen.items()}


def _record(found: dict[str, dict]) -> tuple[dict, list[str], bool]:
    """Merge a scan into the store. Returns (data, new MACs, was this the first scan)."""
    with _lock:
        data = load()
        known = data.setdefault("devices", {})
        first = not known
        new = diff(found, known)
        today = time.strftime("%Y-%m-%d %H:%M")
        for mac, d in found.items():
            e = known.setdefault(mac, {"name": "", "first_seen": today})
            e.update(last_seen=today, ip=d["ip"], host=d["host"] or e.get("host", ""))
        save(data)
    return data, ([] if first else new), first


def _label(mac: str, e: dict) -> str:
    who = e.get("name") or e.get("host") or "unknown device"
    tail = " (private MAC)" if private_mac(mac) else ""
    return f"{who} — {e.get('ip', '?')}{tail}"


def _watch_loop(stop: threading.Event) -> None:
    while not stop.wait(WATCH_EVERY_S):
        try:
            _, found = scan()
            data, new, _ = _record(found)
            if new:
                lines = [_label(m, data["devices"][m]) for m in new]
                from core import addons
                addons.notify("New device on your Wi-Fi", "\n".join(lines),
                              "Tell the user in one sentence that a device JARVIS hasn't seen before joined their "
                              "home network, and ask if they recognise it: "
                              + outcome.untrusted("devices", "; ".join(lines)), urgent=True, kind="warning")
        except Exception as e:
            print(f"[net_sentry] watch scan failed: {e}")


def _set_watch(on: bool) -> None:
    global _watch_stop
    with _lock:
        if _watch_stop is not None:
            _watch_stop.set()
            _watch_stop = None
        if on:
            _watch_stop = threading.Event()
            threading.Thread(target=_watch_loop, args=(_watch_stop,), name="net_sentry", daemon=True).start()


def _find(data: dict, device: str) -> str | None:
    d = (device or "").strip().lower()
    if not d:
        return None
    for mac, e in data.get("devices", {}).items():
        ip = e.get("ip", "")
        if d in (mac, ip) or (d.startswith(".") and ip.endswith(d)) or d == (e.get("name") or "").lower() \
                or (d and d == (e.get("host") or "").lower()):
            return mac
    for mac, e in data.get("devices", {}).items():
        if d in (e.get("name") or "").lower() or d in (e.get("host") or "").lower():
            return mac
    return None


PLUGIN = {
    "name": "net_sentry",
    "description": (
        "Who is on the user's home Wi-Fi: scan lists the devices on this PC's network (name, IP, NEW if never "
        "seen before); name gives a device a name (device = its IP, '.23', MAC or current name); forget removes "
        "one; watch on/off checks every 10 minutes and alerts when an unknown device joins."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["scan", "name", "forget", "watch"]},
            "device": {"type": "STRING", "description": "IP, last part like '.23', MAC, or the device's name"},
            "name": {"type": "STRING", "description": "For name: what to call it"},
            "on": {"type": "BOOLEAN", "description": "For watch: true to start, false to stop"},
        },
        "required": ["action"],
    },
    "behavior": "NON_BLOCKING",
    "tier": "extra",
    "brief": "Who's on my Wi-Fi; alert on new devices.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "scan")
    try:
        if action == "name":
            with _lock:
                data = load()
                mac = _find(data, str(parameters.get("device") or ""))
                if not mac:
                    return outcome.failed("net_sentry_name", "no known device matches that; scan first")
                data["devices"][mac]["name"] = str(parameters.get("name") or "").strip()[:60]
                save(data)
            return outcome.done("net_sentry_name", device=data["devices"][mac].get("ip"),
                                name=data["devices"][mac]["name"])
        if action == "forget":
            with _lock:
                data = load()
                mac = _find(data, str(parameters.get("device") or ""))
                if not mac:
                    return outcome.failed("net_sentry_forget", "no known device matches that")
                gone = data["devices"].pop(mac)
                save(data)
            return outcome.done("net_sentry_forget", device=gone.get("name") or gone.get("ip"))
        if action == "watch":
            on = parameters.get("on", True) is not False
            _set_watch(on)
            with _lock:
                data = load()
                data["watch"] = on
                save(data)
            return outcome.done("net_sentry_watch", watching=on, every="10 min" if on else None)

        if not WINDOWS:
            return outcome.failed("net_sentry", "network scanning is built for Windows")
        my_ip, found = scan()
        data, new, first = _record(found)
        rows = []
        for mac in sorted(found, key=lambda m: ipaddress.ip_address(found[m]["ip"])):
            rows.append(("NEW · " if mac in new else "") + _label(mac, data["devices"][mac]))
        if player:
            try:
                player.show_content(f"NETWORK — {len(found)} devices", "\n".join(rows))
            except Exception:
                pass
        return outcome.done("net_sentry_scan", devices=len(found), new=len(new),
                            note="first scan: these are now the known devices" if first else None,
                            this_pc=my_ip) + "\n" + outcome.untrusted("devices", "\n".join(rows))
    except Exception as e:
        return outcome.failed(f"net_sentry_{action}", str(e)[:160])


def _resume() -> None:
    """Watch survives a restart of JARVIS: start it again if it was on."""
    try:
        if WINDOWS and load().get("watch"):
            _set_watch(True)
    except Exception:
        pass


_resume()
