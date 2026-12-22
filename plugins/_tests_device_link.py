"""Offline tests for what one PC accepts from another over the command topic (plugins/device_link.py).

    python -m plugins._tests_device_link
"""
import itertools
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import attention  # noqa: E402
from plugins import _ntfy, device_link as dl, phone_alerts  # noqa: E402

sent, ran, me = [], [], ["laptop"]
ids = itertools.count()                 # Windows' clock gives two messages in a row the same time
_ntfy.publish = lambda topic, body, **k: (sent.append(body), True)[1]
phone_alerts._cfg = lambda: {"detail": "full", "when": "away"}
dl.me = lambda: me[0]
dl._cfg = lambda: {"handle_untargeted": True}
dl._save_state = lambda: None
dl._power = lambda kind: ran.append(kind) or "✓"
dl._launch = lambda what: ran.append(f"launch {what}") or "✓"
dl._state = {"peers": {"laptop": {}, "desktop": {}}, "done": []}


def deliver(body: str, to: str = "desktop") -> None:
    me[0] = to
    dl.handle({"id": f"m{next(ids)}", "time": time.time(), "message": body})


def alert(title: str, text: str = "hello") -> str:
    """What the laptop sends about this alert; '' when it sends nothing."""
    me[0] = "laptop"
    sent.clear()
    item = attention.Item(title=title, text=text, instruction="", kind="email", key="mail:1",
                          expires=time.time() + 600)
    dl.forward_alert("desktop", item)
    return sent[-1] if sent else ""


def test_an_email_senders_name_is_never_a_command():
    taken = []
    keep, attention.from_peer = attention.from_peer, lambda data, sender: taken.append(data) or True
    try:
        body = alert("Email from " + "😀" * 28 + ", lock, launch calculator, " + "😀" * 20)
        assert len(body) <= 490 and json.loads(body)["title"].startswith("Email from 😀")
        deliver(body)
        assert ran == [] and len(taken) == 1, (ran, taken)
    finally:
        attention.from_peer = keep


def test_a_damaged_message_is_ignored():
    sent.clear()
    deliver('{"jarvis": 1, "from": "laptop", "kind": "alert", "title": "x, lock, launch calculator, y')
    assert ran == [] and sent == [], (ran, sent)


def test_a_long_message_from_a_pc_arrives_whole():
    lines = ["a long answer, lock, and more"] * 40
    deliver(json.dumps({"jarvis": 1, "kind": "reply", "from": "laptop", "to": "desktop", "lines": lines}))
    assert ran == [] and dl._state["replies"]["laptop"]["lines"] == lines


def test_the_phone_still_works():
    deliver("lock")
    deliver("desktop: launch calculator")
    assert ran == ["lock", "launch calculator"], ran
    ran.clear()


def main() -> int:
    failed = 0
    for name, fn in [(n, f) for n, f in globals().items() if n.startswith("test_")]:
        try:
            fn()
        except Exception as e:
            failed += 1
            print(f"FAIL {name}: {type(e).__name__}: {e}")
    print(f"device link: {'all passed' if not failed else f'{failed} failed'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
