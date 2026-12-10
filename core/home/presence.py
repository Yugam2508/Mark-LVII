"""
core/home/presence.py — is the user home? Worked out from the phone's Wi-Fi, without GPS.

The Jarvis app tells the PC (the hub, later the Raspberry Pi) whenever the phone's network changes:
on Wi-Fi or not, and its Wi-Fi address. The phone is home when it is on Wi-Fi with an address in the
home network (the same /24 as the hub, unless set otherwise). No location permission, no SSID.

Phones drop Wi-Fi for a minute all the time (doze, a weak corner, a reboot), so:
    leaving   fires only after the phone has been off home Wi-Fi for LEAVE_AFTER (10 min by default)
    arriving  fires only after a real absence of at least MIN_AWAY (15 min), so a blip never runs
              "I'm home" twice
    the first report after a restart only sets the state; it never fires anything

Pure logic with an injected clock: tested without a phone, and runs the same on the hub.
"""
from __future__ import annotations

import ipaddress
import threading
import time

LEAVE_AFTER = 10 * 60
MIN_AWAY = 15 * 60


def on_home_network(wifi: bool, ip: str, home_prefixes: list[str]) -> bool:
    """True when the phone is on Wi-Fi with an address in one of the home networks.

    A prefix is a CIDR ("192.168.1.0/24") or a plain start of an address ("192.168.1.").
    """
    if not wifi or not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return False
    if addr.is_loopback or str(addr).startswith("100."):   # 100.64/10 is Tailscale, never "home"
        return False
    for p in home_prefixes or []:
        p = str(p).strip()
        if not p:
            continue
        if "/" in p:
            try:
                if addr in ipaddress.ip_network(p, strict=False):
                    return True
            except ValueError:
                continue
        elif str(addr).startswith(p):
            return True
    return False


def prefix_of(ip: str) -> str:
    """'192.168.1.23' -> '192.168.1.0/24' (the hub's own network, the default home)."""
    try:
        return str(ipaddress.ip_network(f"{ip}/24", strict=False))
    except ValueError:
        return ""


class Presence:
    def __init__(self, clock=time.time, leave_after: float = LEAVE_AFTER, min_away: float = MIN_AWAY):
        self._clock = clock
        self.leave_after, self.min_away = leave_after, min_away
        self._lock = threading.Lock()
        self.state = "unknown"          # home | away | unknown
        self.since = clock()
        self._left_at: float | None = None   # phone went off home Wi-Fi; "leave" pending until confirmed
        self.last_report = 0.0

    def report(self, at_home: bool) -> list[str]:
        """A network report from the phone. Returns events to fire now ('arrive')."""
        now = self._clock()
        with self._lock:
            self.last_report = now
            if at_home:
                self._left_at = None
                if self.state == "away":
                    away_for = now - self.since
                    self.state, self.since = "home", now
                    return ["arrive"] if away_for >= self.min_away else []
                if self.state == "unknown":
                    self.state, self.since = "home", now
                return []
            if self.state == "unknown":
                self.state, self.since = "away", now
                return []
            if self.state == "home" and self._left_at is None:
                self._left_at = now
            return []

    def tick(self) -> list[str]:
        """Called every few seconds. Returns ['leave'] when the phone has been gone long enough."""
        now = self._clock()
        with self._lock:
            if self.state == "home" and self._left_at is not None and now - self._left_at >= self.leave_after:
                self.state, self.since, self._left_at = "away", self._left_at, None
                return ["leave"]
            return []

    def set(self, state: str) -> None:
        """The user said so ("I'm home", "I'm leaving"). Sets the state without firing anything."""
        if state not in ("home", "away"):
            return
        with self._lock:
            if state != self.state:
                self.state, self.since = state, self._clock()
            self._left_at = None

    def describe(self) -> str:
        mins = int((self._clock() - self.since) // 60)
        pending = " (phone off home Wi-Fi; 'leaving' pending)" if self._left_at else ""
        if self.state == "unknown":
            return "not known yet (no report from the phone)"
        return f"{self.state} for {mins} min{pending}"
