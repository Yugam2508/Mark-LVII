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
