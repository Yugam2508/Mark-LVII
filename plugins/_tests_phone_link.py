"""
Self-tests for the PC side of the phone link: the phone page's port, the Windows
firewall repair, a phone that drops out, and commands between PCs.

    python -m plugins._tests_phone_link

Nothing leaves this computer: ntfy is replaced, and the page runs on a spare local port.
"""
from __future__ import annotations

import asyncio
import codecs
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

from dashboard import server as ds
from plugins import _ntfy
from plugins import device_link as dl


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _server() -> ds.DashboardServer:
    with mock.patch.object(ds.DashboardServer, "_load_devices", lambda self: {}):
        return ds.DashboardServer()


async def _answers(port: int, tries: int = 60) -> bool:
    for _ in range(tries):
        try:
            _r, w = await asyncio.open_connection("127.0.0.1", port)
            w.close()
            return True
        except OSError:
            await asyncio.sleep(0.05)
    return False


def _page(port: int):
    return mock.patch.multiple(ds, PORT=port, _PORT_RETRY_SECONDS=0.1,
                               report_network_access=lambda *_: True)


def test_page_comes_back_after_an_engine_crash():
    port = _free_port()

    async def engine():
        d = _server()
        task = asyncio.create_task(d.serve())
        assert await _answers(port), d._bind_error
        assert not d._bind_error and not task.done()
        raise RuntimeError("engine crashed")
    with _page(port):
        for _ in range(2):
            try:
                asyncio.run(engine())
            except RuntimeError as e:
                assert "engine crashed" in str(e)


def test_taken_port_is_reported_then_used_when_free():
    port = _free_port()

    async def go():
        other = socket.socket()
        other.bind(("0.0.0.0", port))
        other.listen()
        d = _server()
        task = asyncio.create_task(d.serve())
        await asyncio.sleep(0.3)
        assert "already in use" in d._bind_error and not task.done()
        other.close()
        await asyncio.sleep(0.3)
        assert await _answers(port) and not d._bind_error
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    with _page(port):
        asyncio.run(go())


def test_only_this_pcs_own_pages_get_an_answer():
    from core import web_guard as wg
    for host in ("192.168.1.8:8000", "100.64.0.1:8000", "[::1]:8000", "localhost:8000", "desktop:8000",
                 "desktop.tail1234.ts.net", "desktop.local:8000"):
        assert wg.host_allowed(host), host
    for host in ("evil.example.com:8000", "", "evil.com.", "ts.net.evil.com"):
        assert not wg.host_allowed(host), host
    assert wg.origin_allowed("http://100.64.0.1:8000", "100.64.0.1:8000")
    assert wg.origin_allowed("https://pc.tail1.ts.net", "pc.tail1.ts.net")
    for origin in ("null", "http://evil.com", "http://100.64.0.1:9000", "http://100.64.0.1.evil.com:8000"):
        assert not wg.origin_allowed(origin, "100.64.0.1:8000"), origin


async def _http(port: int, method: str, path: str, body: str = "", **headers) -> tuple[int, str]:
    r, w = await asyncio.open_connection("127.0.0.1", port)
    head = {"Host": f"127.0.0.1:{port}", "Content-Length": str(len(body)), "Connection": "close",
            **{k.replace("_", "-"): v for k, v in headers.items()}}
    w.write((f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in head.items())
             + "\r\n" + body).encode())
    raw = (await asyncio.wait_for(r.read(), 10)).decode("utf-8", "replace")
    w.close()
    return int(raw.split()[1]), raw


def test_page_refuses_strangers_and_revoking_ends_open_connections():
    from core import tailnet
    port = _free_port()

    async def go():
        import websockets
        d = _server()
        d._save_devices = lambda: None
        task = asyncio.create_task(d.serve())
        assert await _answers(port)
        mine = lambda who: "phone" if who == "100.64.0.9" else ""
        with mock.patch.object(tailnet, "owned_device", mine), \
             mock.patch.object(ds, "tailnet_trust_enabled", lambda: True):
            fwd = {"X_Forwarded_For": "100.64.0.9"}
            assert (await _http(port, "POST", "/api/pair", "{}", **fwd))[0] == 200, "the app still pairs"
            # a web page on a trusted device, by address and through its own domain
            assert (await _http(port, "POST", "/api/pair", "{}", Origin="http://evil.com", **fwd))[0] == 403
            assert (await _http(port, "POST", "/api/pair", "{}", Host="evil.com:8000",
                                Origin="http://evil.com:8000", **fwd))[0] == 403
            # a stranger claiming to be the phone: the proxy's own entry comes last
            assert (await _http(port, "POST", "/api/pair", "{}",
                                X_Forwarded_For="100.64.0.9, 203.0.113.5"))[0] == 401
        code, raw = await _http(port, "GET", "/login")
        assert code == 200 and "x-frame-options: DENY" in raw, raw[:300]

        for _ in range(ds._LOGIN_MAX_TRIES):
            await _http(port, "GET", "/auto-login?key=WRONG", X_Forwarded_For="203.0.113.7")
        good = d.new_key()
        assert "Link Expired" in (await _http(port, "GET", f"/auto-login?key={good}",
                                              X_Forwarded_For="203.0.113.7"))[1], "guessing is slowed"

        d._tokens.update(me=time.time(), lost=time.time())
        url = f"ws://127.0.0.1:{port}/ws?token="
        try:
            async with websockets.connect(url + "me", origin="http://evil.com"):
                raise AssertionError("a foreign page opened the command socket")
        except websockets.exceptions.InvalidStatus:
            pass
        async with websockets.connect(url + "me") as keep, websockets.connect(url + "lost") as lost:
            assert (await _http(port, "POST", "/api/revoke-devices", Authorization="Bearer me"))[0] == 200
            try:
                while True:
                    await asyncio.wait_for(lost.recv(), 5)
            except websockets.exceptions.ConnectionClosed:
                pass
            await keep.ping()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    with _page(port):
        asyncio.run(go())


def test_lost_phone_does_not_hold_up_the_voice():
    class Gone:
        async def send_bytes(self, _b):
            await asyncio.sleep(60)
        send_json = send_bytes

    async def go():
        d, ws = _server(), Gone()
        d._audio_out[ws] = {}
        d._clients.add(ws)
        start = time.monotonic()
        await d.send_phone_audio(b"\0\0")
        await d.broadcast({"type": "sys", "text": "x"})
        assert time.monotonic() - start < 5 and not d.phone_audio_active() and not d._clients
    with mock.patch.object(ds, "_PHONE_SEND_SECONDS", 0.1):
        asyncio.run(go())


def test_a_phone_nobody_looks_at_is_not_woken_every_ten_seconds():
    class Phone:
        def __init__(self):
            self.got = []

        async def send_json(self, m):
            self.got.append(m)

    base = {"type": "pc_status", "cpu": 5, "mem": 40, "battery": 84, "charging": False, "missions": ["Trip in 3 days"]}

    async def go():
        d, old, new = _server(), Phone(), Phone()
        d._clients |= {old, new}
        d._phones = {old: {}, new: {"watching": False}}          # an older app never says whether it is watching
        for cpu in range(30):
            await d.send_status({**base, "cpu": cpu, "battery": 84 - cpu % 3})
        assert len(old.got) == 30 and len(new.got) == 1, (len(old.got), len(new.got))
        await d.send_status({**base, "charging": True})
        await d.send_status({**base, "charging": True, "missions": []})
        assert len(new.got) == 3
        d._phones[new]["watching"] = True
        await d.send_status({**base, "charging": True, "missions": []})
        assert len(new.got) == 4
    asyncio.run(go())
    assert ds.status_due(None, base)
    assert not ds.status_due((0, base), base, now=599) and ds.status_due((0, base), base, now=600)
    focus = {**base, "missions": ["Focus · essay · 42 min left"]}
    later = {**base, "missions": ["Focus · essay · 40 min left"]}
    assert not ds.status_due((0, focus), later, now=60) and ds.status_due((0, focus), later, now=120)


def test_a_linked_phone_hears_what_changed_here():
    from core import phone_brain
    port, known = _free_port(), ["a"]

    def news(seen=""):
        return known[0], ({"type": "phone_memory", "is": known[0]} if known[0] != seen else None)

    async def go():
        import websockets
        d = _server()
        d._save_devices = lambda: None
        d._tokens["me"] = time.time()
        task = asyncio.create_task(d.serve())
        assert await _answers(port)
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws?token=me") as ws:
            await ws.send(json.dumps({"type": "hello", "name": "phone", "abilities": []}))
            got = []
            while len(got) < 2:
                m = json.loads(await asyncio.wait_for(ws.recv(), 5))
                if m.get("type") == "phone_memory":
                    got.append(m["is"])
                    known[0] = "b"
            assert got == ["a", "b"], got
        await asyncio.sleep(0.2)
        assert not [t for t in asyncio.all_tasks() if "_keep_phone_current" in repr(t)], "it stops with the link"
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    with _page(port), mock.patch.object(phone_brain, "news", news), mock.patch.object(ds, "_PHONE_NEWS_SECONDS", 0.05):
        asyncio.run(go())


def test_firewall_repair_deletes_the_block_rule_by_name():
    program = sys.executable.lower()
    blocked, scripts = [True], []

    def fake_run(cmd, **_kw):
        out = ""
        if "name=all" in cmd and blocked:
            out = f"Rule Name:   My Python\nProgram:   {program}\nAction:   Block\n"
        elif str(cmd[0]).endswith(".bat"):
            scripts.append(Path(cmd[0]).read_text())
            blocked.clear()
        return subprocess.CompletedProcess(cmd, 0, out, "")

    if os.name != "nt":
        codecs.register(lambda n: codecs.lookup("utf-8") if n == "mbcs" else None)
    with mock.patch.object(sys, "platform", "win32"), mock.patch.object(ds, "_BLOCK_CACHE", None), \
         mock.patch.object(subprocess, "run", fake_run):
        assert ds.blocking_firewall_rules()
        ds._ensure_network_access(8000, 8001)
        assert 'delete rule name="My Python" dir=in' in scripts[0], scripts[0]
        assert not ds.blocking_firewall_rules()


def _pc(**state):
    return mock.patch.multiple(dl, me=lambda: "laptop", _state={"peers": {}, "done": [], **state},
                               _save_state=lambda: None, _cfg=lambda: {})


def test_offline_send_says_so():
    with _pc(), mock.patch.object(_ntfy, "publish", lambda *a, **k: False):
        start = time.time()
        res = dl.run({"action": "send", "device": "desktop", "command": "lock"})
        assert res.startswith("status=failed") and "nothing was sent" in res and time.time() - start < 2, res


def test_alert_goes_to_the_pc_in_use_and_is_confirmed():
    """The desktop hands an alert to the laptop you are at; the laptop says it took it."""
    from core import attention
    sent, took = [], []

    def publish(_kind, body, **_kw):
        assert len(body) <= 500, len(body)          # handle() reads no more than that
        sent.append(json.loads(body))
        return True

    def arrive(n, body, age=0):
        dl.handle({"id": str(n), "time": time.time() - age, "message": json.dumps(body)})

    alerts = mock.patch("plugins.phone_alerts._cfg", lambda: {"detail": "sender_subject", "when": "away",
                                                              "away_minutes": 10})
    with mock.patch.object(_ntfy, "publish", publish), alerts:
        with _pc():
            assert not dl.tell_peers(["x"]) and not sent     # one PC only: nothing leaves it
        with _pc(peers={"desktop": {}}):
            assert dl.active_peer() == ""
            arrive(1, {"jarvis": 1, "kind": "here", "from": "desktop", "on": True})
            assert dl.active_peer() == "desktop"
            arrive(2, {"jarvis": 1, "kind": "hello", "from": "desktop", "ip": "1.2.3.4"})
            assert dl.active_peer() == "desktop"             # a hello doesn't forget it
            item = attention.Item("Email from Zoë", "é" * 900, "SECRET", kind="email", key="mail:1",
                                  expires=time.time() + 600)
            assert dl.forward_alert("desktop", item)
            alert = sent.pop()
            assert alert["to"] == "desktop" and "SECRET" not in json.dumps(alert) and alert["text"], alert
            arrive(3, {"jarvis": 1, "kind": "here", "from": "desktop", "on": False})
            assert dl.active_peer() == ""
        alert.update({"from": "desktop", "to": "laptop"})
        with _pc(peers={"desktop": {}}), \
             mock.patch.object(attention, "from_peer", lambda d, s: took.append((d["kind"], s)) or True):
            arrive(4, alert, age=3600)
            assert not took                                  # an hour old: too late to bring up
            arrive(5, alert)
            assert took == [("email", "desktop")] and sent[-1]["kind"] == "alerted" and sent[-1]["id"] == item.id
        with mock.patch("plugins.phone_alerts._cfg", lambda: {"detail": "minimal"}), \
             _pc(peers={"desktop": {}}):
            assert not dl.forward_alert("desktop", item)     # "no details leave this PC"


def test_send_to_all_collects_every_answer():
    def publish(_kind, body, **_kw):
        for pc in ("desktop", "hub"):
            dl.handle({"id": pc, "time": time.time(), "message": json.dumps(
                {"jarvis": 1, "kind": "reply", "from": pc, "to": "laptop", "lines": ["ok"]})})
        return True
    with _pc(peers={"desktop": {}, "hub": {}}), mock.patch.object(_ntfy, "publish", publish):
        assert sorted(dl._send("all", "status", wait=2)) == ["desktop: ok", "hub: ok"]


def test_commands_wait_for_a_slow_network_at_start():
    online, ran, asked = [False], [], []

    def publish(*_a, **_k):
        was, online[0] = online[0], True          # up by the second try
        return was

    def poll(_kind, since):
        asked.append(since)
        return [{"id": "1"}] if online[0] else []

    class Stop(threading.Event):
        def wait(self, timeout=None):
            return super().wait(0) if (timeout or 0) < 3600 else super().wait(timeout)
    stop = Stop()
    try:
        with _pc(), mock.patch.object(_ntfy, "publish", publish), mock.patch.object(_ntfy, "poll", poll), \
             mock.patch.object(_ntfy, "listen", lambda *a, **k: asked.append(k["since"])), \
             mock.patch.multiple(dl, _stop=stop, handle=ran.append, _load_state=dict), \
             mock.patch.object(dl.time, "sleep", lambda _s: None):
            dl._run()
        assert ran == [{"id": "1"}] and asked == ["3h", "1m"], (ran, asked)
    finally:
        stop.set()


def _main() -> int:
    failed = 0
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_")]
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception as e:
            failed += 1
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
    print(f"{len(tests) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
