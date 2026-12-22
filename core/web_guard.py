"""
core/web_guard.py — which requests the phone page answers at all.

The page trusts devices on the owner's Tailscale account and can pair one without a key. A web
page open in a browser on such a device could use that trust: by posting to this PC's address
directly, or by pointing its own domain name at it ("DNS rebinding"), which makes the browser
treat the answer as the attacker's own. Neither can fake these two headers:

    Host     must be an address or a name only a private network uses, never a public domain.
    Origin   when a browser sends one with anything but a plain read, it must be this same page.

The Android app and Alexa send no Origin and are not affected. A public name of your own (a
reverse proxy, say) can be allowed with "dashboard_hosts": ["jarvis.example.com"] in
config/api_keys.json.
"""
from __future__ import annotations

import ipaddress
import json
import socket
from pathlib import Path
from urllib.parse import urlsplit

CONFIG = Path(__file__).resolve().parent.parent / "config" / "api_keys.json"
_PRIVATE_ENDINGS = (".ts.net", ".local", ".lan", ".localhost", ".home.arpa", ".internal")
_DEFAULT_PORTS = {"http": 80, "https": 443, "ws": 80, "wss": 443}

HEADERS = ((b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"),
           (b"referrer-policy", b"no-referrer"), (b"cache-control", b"no-store"))


def _extra_hosts() -> set[str]:
    try:
        hosts = json.loads(CONFIG.read_text(encoding="utf-8")).get("dashboard_hosts") or []
        return {str(h).strip().lower() for h in ([hosts] if isinstance(hosts, str) else hosts)}
    except (OSError, ValueError, AttributeError, TypeError):
        return set()


def _split(authority: str) -> tuple[str, int | None]:
    try:
        parts = urlsplit("//" + authority)
        return (parts.hostname or "").rstrip("."), parts.port
    except ValueError:
        return "", None


def host_allowed(host_header: str) -> bool:
    name, _port = _split(host_header)
    if not name:
        return False
    try:
        ipaddress.ip_address(name.split("%")[0])
        return True                                  # typed as an address: nothing to rebind
    except ValueError:
        pass
    return ("." not in name                          # "desktop": never a public domain
            or name.endswith(_PRIVATE_ENDINGS)
            or name in (socket.gethostname().lower(), socket.getfqdn().lower())
            or name in _extra_hosts())


def origin_allowed(origin: str, host_header: str) -> bool:
    """`origin` is this same page. The scheme is not compared: behind `tailscale serve` the
    browser speaks https and this server http."""
    try:
        parts = urlsplit(origin)
        name, port = (parts.hostname or "").rstrip("."), parts.port
    except ValueError:
        return False
    if not name or parts.scheme not in _DEFAULT_PORTS:      # includes "null"
        return False
    default = _DEFAULT_PORTS[parts.scheme]
    host, host_port = _split(host_header)
    return name == host and (port or default) == (host_port or default)


class WebGuard:
    """ASGI middleware: refuses foreign requests, for pages and WebSockets alike."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = {}
        for k, v in scope.get("headers") or []:
            headers.setdefault(k.lower(), v.decode("latin-1"))
        host, origin = headers.get(b"host", ""), headers.get(b"origin")
        reads = scope["type"] == "http" and scope.get("method") in ("GET", "HEAD")
        if not host_allowed(host) or (origin is not None and not reads and not origin_allowed(origin, host)):
            return await self._refuse(scope, receive, send)

        async def with_headers(message):
            if message["type"] == "http.response.start":
                have = {k.lower() for k, _ in message.get("headers") or []}
                message = {**message, "headers": [*(message.get("headers") or []),
                                                  *(h for h in HEADERS if h[0] not in have)]}
            await send(message)
        await self.app(scope, receive, with_headers if scope["type"] == "http" else send)

    @staticmethod
    async def _refuse(scope, receive, send):
        if scope["type"] == "websocket":
            await receive()                          # the connect message
            return await send({"type": "websocket.close", "code": 1008})
        body = b'{"ok": false, "error": "This address is not one of this PC\'s own. Open the page from Remote Control."}'
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
