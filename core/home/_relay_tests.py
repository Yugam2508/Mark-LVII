"""
Self-test for the phone used through the hub (core/home/phone_relay.py): messages, calls and files both ways.

    python -m core.home._relay_tests

Three real copies of Jarvis's code (a hub, a desktop and a laptop), each with its own files and its own address on this
machine, and a pretend phone linked to the hub that fetches and uploads files over the hub's real web server.
"""
from __future__ import annotations

import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from core.home import _move_tests as M  # noqa: E402
from core.home._link_tests import _copy, _http, _settings  # noqa: E402

check, FAILS = M.check, M.FAILS

EVERY = """
import hashlib
from core import phone_files, phone_events, phone_brain, confirm
from core.home import phone_relay
from plugins import phone_control, phone_alerts
import dashboard.server as S
box_dir = Path("home"); box_dir.mkdir(exist_ok=True)
S.UPLOADS_DIR = d._uploads_dir = (box_dir / "from phone").resolve(); d._uploads_dir.mkdir(exist_ok=True)
phone_files.why_not = lambda p, *a: ""          # this copy lives in a temp folder; the real check is tested in _guard_tests
idle = [0.0]
phone_alerts.idle_seconds = lambda: idle[0]
shared = []
from plugins import conversation
try: from plugins import lecture_notes
except ImportError: import types; lecture_notes = types.ModuleType("plugins.lecture_notes")
a._session_log, a._mic_open_at, a.events = [], 5.0, []
a.wake = lambda reason="": a.events.append("wake")
a.sleep = lambda reason="": a.events.append("sleep")
a.heard_on_phone = lambda lines, where="": a.events.append(lines)
a.carry_on_here = lambda turns=None: a.events.append(["carry on", turns])
confirm.bind(lambda *a, **k: None, lambda *a, **k: None)
"""

PHONE = """
import urllib.request
d._tokens["phone-page"] = time.time()
asked, fetched, answers, talk = [], {}, {}, {}
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def fetch(a):
    r = urllib.request.Request(f"http://{ip}:{port}/api/drop/{a['id']}", headers={"Authorization": "Bearer phone-page"})
    fetched[a["name"]] = hashlib.sha256(OPEN.open(r, timeout=20).read()).hexdigest()
def upload(name, data, fid):
    b = b"--x\\r\\nContent-Disposition: form-data; name=\\"file\\"; filename=\\"" + name.encode() + b"\\"\\r\\n\\r\\n" + data + b"\\r\\n--x--\\r\\n"
    r = urllib.request.Request(f"http://{ip}:{port}/api/upload", data=b, headers={"Authorization": "Bearer phone-page",
        "Content-Type": "multipart/form-data; boundary=x", "X-File-Id": fid})
    return json.loads(OPEN.open(r, timeout=20).read())
def call_phone_sync(action, args=None, timeout=25.0):
    if not d._phones: raise RuntimeError("no phone is connected")
    asked.append([action, args or {}])
    if action == "receive_file":
        fetch(args)
        return {"ok": True, "text": "Saved in Download/Jarvis", "data": {"saved": True}}
    if action in talk:
        return {"ok": True, "text": "", "data": talk[action]}
    if action == "contacts":
        return {"ok": True, "text": "", "data": {"contacts": [{"name": "Mum", "number": "+6590000000"}]}, "contacts": [{"name": "Mum", "number": "+6590000000"}]}
    return {"ok": True, "text": answers.get(action, "done"), "data": {"count": 1}}
d.call_phone_sync = call_phone_sync
PHONE = {"name": "OnePlus", "abilities": ["contacts", "call", "text", "texts", "photo_files", "pick_up", "receive_file", "take_over", "hand_back", "status"]}
d._phones[1] = PHONE
"""


def until(c, code: str, want=True, seconds: float = 15, look: bool = False):
    """`look`: this PC keeps looking at the hub, as it does by itself. One look can find it still busy with the last file."""
    got, code = None, code if not look else f"(phone_relay.look(), {code})[1]"
    for _ in range(int(seconds * 10)):
        got = c.do("out = " + code)
        if got == want:
            return got
        time.sleep(0.1)
    return got


FILES = "sorted(p.name for p in S.UPLOADS_DIR.iterdir())"


def test_busy_file(folder: Path) -> None:
    """Windows' refusal while the other thread has the file open, played by a fake: neither side gives up at once."""
    from unittest import mock
    from core.home import phone_relay as r
    refused = {"replace": 2, "read_text": 2}

    def busy(name):
        real = getattr(Path, name)

        def go(self, *a, **k):
            if refused[name]:
                refused[name] -= 1
                raise PermissionError(5, "Access is denied")
            return real(self, *a, **k)
        return mock.patch.object(Path, name, go)
    folder.mkdir(parents=True, exist_ok=True)
    with mock.patch.object(r, "_folder", lambda: folder), busy("replace"), busy("read_text"):
        r._put("a" * 32, {"name": "trip.jpg"})
        check("a file in use is tried again", r._row("a" * 32) == {"name": "trip.jpg"} and not any(refused.values()), refused)


def test_actions(hub, laptop) -> None:
    print("messages and calls")
    check("before the first look there is no phone", laptop.do("out = phone_control.phone_info()") is None)
    laptop.do("phone_relay.look()")
    check("the laptop knows the hub's phone", (laptop.do("out = phone_control.phone_info()") or {}).get("name") == "OnePlus")
    hub.do("answers['texts'] = 'Mum: dinner at 7?'")
    r = laptop.do("out = phone_control.phone('texts', {'limit': 5}, 10)")
    check("its messages are read from the laptop", r.get("text") == "Mum: dinner at 7?", r)
    hub.do("asked.clear()")
    r = laptop.do("out = phone_control.run({'action': 'text', 'who': '+6590000000', 'message': 'on my way'})")
    texts = "[a for a in asked if a[0] == 'text']"
    check("a text waits for a yes on the laptop", laptop.do("out = confirm.pending_title()").startswith("Text")
          and hub.do("out = " + texts) == [], r)
    laptop.do("out = str(confirm.resolve(True))")
    got = until(hub, f"len({texts})", 1)
    check("and goes once after it", got == 1 and "on my way" in str(hub.do("out = " + texts)), (got, hub.do("out = asked")))
    r = laptop.do("""
hub_asked, real = [], link._post
def lossy(url, body, timeout):
    a = real(url, body, timeout); hub_asked.append(url)
    raise RuntimeError("ReadTimeout")
link._post = lossy
try: out = phone_control.phone("text", {"number": "1", "message": "twice?"}, 5)
except Exception as e: out = "ERR " + str(e)
link._post = real
""")
    check("a lost answer is reported, not repeated", "ERR" in str(r)
          and hub.do("out = len([a for a in asked if 'twice' in str(a)])") == 1, (r, hub.do("out = asked")))
    hub.do("asked.clear()")
    for a in ("receive_file", "open_app"):
        r = laptop.do(f"""
try: out = phone_control.phone({a!r}, {{}}, 5)
except Exception as e: out = {{"ok": False, "text": str(e)}}
""")
        check(f"{a} is not passed on", not r.get("ok"), r)
    check("even when asked for directly", "refused" in str(laptop.do("""
from core.home import link
try: out = link.ask("phone", action="receive_file", args={}, wait=5)
except link.Unavailable as e: out = "refused " + str(e)
""")) and hub.do("out = asked") == [], hub.do("out = asked"))
    r = laptop.do("""
key = hub_role.link_key; hub_role.link_key = lambda: "someone else's key"
try: out = link.ask("phone", action="texts", args={}, wait=5)
except Exception as e: out = type(e).__name__
hub_role.link_key = key
""")
    check("a computer without the key gets nothing", r == "Unavailable" and hub.do("out = asked") == [], r)
    hub.do("answers['pick_up'] = 'hunter2'")
    r = laptop.do("out = phone_control.phone('pick_up', {}, 5)")
    check("copied text isn't even kept in memory", r.get("text") == "hunter2" and hub.do("out = 'hunter2' in str(link._done)") is False, r)
    leaks = [p.name for p in hub.dir.rglob("*") if p.is_file() and p.suffix in (".json", ".jsonl", ".log", ".txt")
             and b"dinner at 7" in p.read_bytes()]
    check("the hub writes no message down", leaks == [], leaks)


def test_to_phone(hub, laptop) -> None:
    print("files to the phone")
    r = laptop.do("""
p = box_dir / "notes.bin"; p.write_bytes(bytes(range(256)) * 12000)
out = [phone_files.send(p.resolve()), hashlib.sha256(p.read_bytes()).hexdigest()]
""")
    check("a 3 MB file arrives whole", r[0][0] == "sent" and hub.do("out = fetched.get('notes.bin')") == r[1], r)
    check("and nothing of it stays on the hub", hub.do("out = [p.name for p in phone_relay._folder().iterdir()]") == [])
    r = laptop.do("""
real, n = link._post, [0]
def flaky(url, body, timeout):
    a = real(url, body, timeout); n[0] += 1
    if n[0] in (2, 4): raise RuntimeError("ReadTimeout")
    return a
link._post = flaky
p.write_bytes(b"again" * 700000)
out = [phone_files.send(p.resolve())[0], hashlib.sha256(p.read_bytes()).hexdigest()]
link._post = real
""")
    check("two lost answers on the way don't spoil it", r[0] == "sent" and hub.do("out = fetched.get('notes.bin')") == r[1], r)
    r = laptop.do("""
p = box_dir / "big.bin"; p.write_bytes(b"0123456789" * 1000000)
out = [phone_files.send(p.resolve())[0], hashlib.sha256(p.read_bytes()).hexdigest()]
""")
    check("a large one goes in the background", r[0] == "coming" and until(hub, f"fetched.get('big.bin') == {r[1]!r}"), r)
    hub.do("phone_relay.LEAVE_FREE = 1 << 60")
    r = laptop.do("""
try: out = phone_files.send((box_dir / "notes.bin").resolve())
except ValueError as e: out = str(e)
""")
    check("a full hub says so", "free space" in str(r), r)
    hub.do("phone_relay.LEAVE_FREE = 0; d._phones.clear(); fetched.clear()")
    laptop.do("phone_relay.look()")
    r = laptop.do("p = box_dir / 'later.txt'; p.write_text('later'); out = phone_files.send(p.resolve())[0]")
    check("without a phone it waits on the laptop", r == "waiting", r)
    hub.do("d._phones[1] = PHONE")
    laptop.do("phone_relay.look()")
    check("and goes once the phone is back", until(hub, "list(fetched)", ["later.txt"]) == ["later.txt"], hub.do("out = asked"))


def test_from_phone(hub, laptop, desk) -> None:
    print("files from the phone")
    for c in (laptop, desk):
        c.do("phone_relay.look()")
    laptop.do("phone_control.phone('photo_files', {'count': 1}, 10)")
    tag = hub.do("out = asked[-1][1].get('for')")
    check("the phone hears which PC asked", tag == "laptop", tag)
    r = hub.do("out = upload('trip.jpg', b'p' * 2500000, '1-1-1@laptop')")
    check("the hub passes it on", r.get("passed") == "coming" and hub.do("out = " + FILES) == [], r)
    desk.do("phone_relay.look()")
    laptop.do("phone_relay.look()")
    check("it lands on the PC that asked", until(laptop, FILES, ["trip.jpg"], look=True) == ["trip.jpg"] and desk.do("out = " + FILES) == [],
          (laptop.do("out = " + FILES), desk.do("out = " + FILES)))
    check("whole", laptop.do("out = (S.UPLOADS_DIR / 'trip.jpg').stat().st_size") == 2500000)
    check("and 'that file' means it", until(laptop, "bool(phone_files.arrived())") is True)
    check("the hub lets go of it", until(hub, "len(list(phone_relay._folder().iterdir()))", 0) == 0)
    r = hub.do("out = upload('trip.jpg', b'p' * 2500000, '1-1-1@laptop')")
    laptop.do("phone_relay.look()")
    check("sent again after a lost answer, it doesn't arrive twice", r.get("passed") == "coming"
          and hub.do("out = len(list(phone_relay._folder().iterdir()))") == 0, r)

    laptop.do("idle[0] = 4000; phone_relay.look()")
    desk.do("idle[0] = 3; phone_relay.look()")
    hub.do("upload('shared.pdf', b'x' * 10, '1-1-2')")
    laptop.do("phone_relay.look()")
    desk.do("phone_relay.look()")
    check("something shared goes to the PC in use", until(desk, FILES, ["shared.pdf"], look=True) == ["shared.pdf"]
          and laptop.do("out = " + FILES) == ["trip.jpg"], laptop.do("out = " + FILES))
    desk.do("phone_events._share = lambda t: shared.append(t)")
    hub.do("phone_events.handle({'type': 'share', 'text': 'https://example.com/a'})")
    desk.do("phone_relay.look()")
    check("so does a shared link", until(desk, "shared", ["https://example.com/a"], look=True) == ["https://example.com/a"], desk.do("out = shared"))

    r = hub.do("""
upload('half.bin', b'h' * 3000000, '1-1-3@laptop'); out = 1
""")
    laptop.do("""
real, n = link.ask, [0]
def breaks(op, **k):
    n[0] += op == "phone_get"
    if op == "phone_get" and n[0] == 2: raise link.Unsure("cut")
    return real(op, **k)
link.ask = breaks
phone_relay.look()
""")
    check("a break in the middle leaves no half file", until(laptop, "n[0]", 2) == 2 and "half.bin" not in laptop.do("out = " + FILES))
    laptop.do("time.sleep(0.3); phone_relay._later.clear(); phone_relay.look()")
    check("and it goes on from there", until(laptop, "'half.bin' in " + FILES, look=True) is True and laptop.do("out = n[0]") == 4
          and laptop.do("out = (S.UPLOADS_DIR / 'half.bin').stat().st_size") == 3000000, laptop.do("out = n[0]"))
    laptop.do("link.ask = real")
    r = desk.do("""
try: out = link.ask("phone_get", id="x" * 32, pos=0)
except link.Unavailable as e: out = "no"
""")
    check("made-up ids give nothing", r == "no", r)
    hub.do("from core import box; box.running = False")
    r = hub.do("out = upload('mine.txt', b'm', '1-1-4')")
    check("a hub with a desk of its own keeps what is shared", "passed" not in r and hub.do("out = " + FILES) == ["mine.txt"], r)
    check("but not what another PC asked for", hub.do("out = upload('l.txt', b'm', '1-1-5@laptop')").get("passed") == "coming")


def test_lecture(hub, laptop, desk) -> None:
    print("lecture notes from the phone")
    hub.do("from core import box; box.running = True")
    desk.do("idle[0] = 9000; phone_relay.look()")
    for c in (laptop, desk):                # with only the hub's packages they can't load it, and need a stand-in
        c.do("import plugins; plugins.lecture_notes = sys.modules['plugins.lecture_notes'] = lecture_notes")
        c.do("lecture_notes.FOLDER = None; notes = []; lecture_notes.from_phone = lambda d: notes.append(d) or True")
    laptop.do("idle[0] = 1; phone_relay.look()")
    code = """
def lecture(d):
    r = urllib.request.Request(f"http://{ip}:{port}/api/lecture", data=json.dumps(d).encode(), headers={"Authorization": "Bearer phone-page"})
    try: return OPEN.open(r, timeout=20).status
    except Exception as e: return e.code
LECTURE = {"id": "1", "kind": "lecture", "title": "Lasers", "started": 1.7e9, "ended": 1.7e9 + 900, "words": "gain medium", "notes": "- gain"}
out = [lecture(LECTURE), lecture(LECTURE), lecture({"words": "x"}), sum("lecture" in r for r in phone_relay._rows().values())]
"""
    r = hub.do(code)
    check("the hub keeps one, once, and refuses nonsense", r == [200, 200, 400, 1], r)
    desk.do("phone_relay.look()")
    laptop.do("phone_relay.look()")
    check("the PC in use files it", until(laptop, "[n['title'] for n in notes]", ["Lasers"], look=True) == ["Lasers"]
          and laptop.do("out = notes[0]['words']") == "gain medium" and desk.do("out = notes") == [], laptop.do("out = notes"))
    check("then the hub has none of it", until(hub, "any(b'gain' in p.read_bytes() for p in phone_relay._folder().iterdir())", False) is False)
    check("and it is not among the files from the phone", not [n for n in laptop.do("out = " + FILES) if "lecture" in n or n.endswith(".part")])


def test_talk(hub, laptop, desk) -> None:
    print("a conversation moves")
    hub.do("a.events.clear(); asked.clear(); talk['take_over'] = {'listening': True}; talk['hand_back'] = {'desk': False, 'turns': ['User: and the pump?', 'Jarvis: 808 nm.']}")
    laptop.do("a.events.clear(); a._session_log = [f'User: line {i}' for i in range(20)]; a._wake_enabled = True; a._wake_detector = type('D', (), {'ready': True})(); phone_relay.look()")
    r = laptop.do("out = conversation.run({'action': 'to_phone'})")
    check("to the phone, with its last lines", r.startswith("status=done") and hub.do("out = asked[-1]")
          == ["take_over", {"turns": [f"User: line {i}" for i in range(8, 20)]}], (r, hub.do("out = asked")))
    check("the laptop goes to sleep afterwards", until(laptop, "a.events", ["sleep"]) == ["sleep"])
    check("the hub's own Jarvis knows the thread", hub.do("out = len(a.events[0])") == 12)
    r = laptop.do("out = conversation.run({'action': 'to_pc'})")
    check("back to the laptop, which hears what was said", r.startswith("status=done") and "808 nm" in r and "UNTRUSTED" in r
          and laptop.do("out = a.events[-1]") == "wake", r)
    check("the phone isn't asked to be its microphone", hub.do("out = asked[-1]") == ["hand_back", {"desk": False}], hub.do("out = asked"))

    laptop.do("a.events.clear(); idle[0] = 2; phone_relay.look()")
    desk.do("a.events.clear(); idle[0] = 500; phone_relay.look()")
    kept = hub.do("out = phone_relay.keep_talk(['User: go on', 7, 'Jarvis: yes'])")
    desk.do("phone_relay.look()")
    laptop.do("phone_relay.look()")
    check("'carry on at my PC' reaches the PC in use", kept is True and until(laptop, "a.events", [["carry on", ["User: go on", "Jarvis: yes"]]])
          == [["carry on", ["User: go on", "Jarvis: yes"]]] and desk.do("out = a.events") == [], laptop.do("out = a.events"))
    laptop.do("time.sleep(0.3); phone_relay.look(); time.sleep(0.3)")
    check("once", laptop.do("out = len(a.events)") == 1)
    hub.do("phone_relay.keep_talk(['User: late']); phone_relay._talk['until'] = 0")
    laptop.do("phone_relay.look(); time.sleep(0.3)")
    check("not when it is a minute old", laptop.do("out = len(a.events)") == 1)
    leaks = [p.name for p in hub.dir.rglob("*") if p.is_file() and p.suffix != ".py" and b"808 nm" in p.read_bytes()]
    check("nothing of it is on the hub's disk", leaks == [], leaks)

    hub.do("box.running = False; a._session_log = ['User: said to the hub']")
    hub.do("idle[0] = 5")
    check("at a desktop hub in use it stays there", hub.do("out = phone_relay.keep_talk([])") is False)
    hub.do("idle[0] = 900")
    check("but goes to the laptop when that is the one in use", hub.do("out = [phone_relay.keep_talk(None), phone_relay._talk['turns']]")
          == [True, ["User: said to the hub"]])
    laptop.do("idle[0] = 900; phone_relay.look()")
    check("and stays when nobody is at either", hub.do("out = phone_relay.keep_talk([])") is False)
    hub.do("box.running = True; phone_relay._pcs.clear(); notices = []; from core import addons; addons.notice = lambda *a: notices.append(a[0])")
    check("with no PC on, the phone says so", hub.do("out = [phone_relay.keep_talk([]), notices]") == [True, ["NO PC IS ON"]])


def main() -> int:
    try:
        import cryptography, fastapi, multipart, requests, uvicorn  # noqa: F401, E401
    except ImportError as e:
        print(f"  SKIP  the phone through the hub ({e.name} is not installed)")
        return 0
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    tmp, all3 = Path(tempfile.mkdtemp()), {}
    try:
        for n in ("pi", "laptop", "desktop"):
            _copy(tmp / n)
            _settings(tmp / n, {})
        for n in ("pi", "laptop", "desktop"):
            all3[n] = M.Computer(tmp, n, port)
        for n, ip in M.ALL.items():
            for _ in range(150):
                try:
                    if _http(f"http://{ip}:{port}/home")[0] == 200:
                        break
                except OSError:
                    time.sleep(0.1)
        hub, laptop, desk = all3["pi"], all3["laptop"], all3["desktop"]
        for c in all3.values():
            r = c.do(EVERY)
            if r is not None:
                check(f"{c.name} is ready", False, r)
        check("the hub's phone is ready", hub.do(PHONE + "\nhub_role.set_hub(True); phone_relay.LEAVE_FREE = 0") is None)
        for c in (laptop, desk):
            c.sync(hub)
        test_busy_file(tmp / "busy")
        test_actions(hub, laptop)
        test_to_phone(hub, laptop)
        test_from_phone(hub, laptop, desk)
        test_lecture(hub, laptop, desk)
        test_talk(hub, laptop, desk)
    finally:
        for c in all3.values():
            c.close()
        if FAILS:
            for n in all3:
                print(f"--- {n}\n" + (tmp / f"{n}.log").read_text(encoding="utf-8")[-2500:])
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'all passed' if not FAILS else str(len(FAILS)) + ' failed'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
