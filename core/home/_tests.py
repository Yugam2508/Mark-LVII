"""
Self-test for core/home (home routines, presence, the Alexa bridge).

    python -m core.home._tests        (or: python -m pytest core/home/_tests.py)

No network, no phone, no Echo: every outside thing is a fake. Lives beside the code it checks, like
providers/_tests.py, so deleting core/home takes its test with it.
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.home import alexa as A          # noqa: E402
from core.home import presence as P       # noqa: E402
from core.home import runner, store       # noqa: E402
from core.home import steps as S          # noqa: E402

_tmp = Path(tempfile.mkdtemp()) / "home_routines.json"
store.PATH = _tmp                          # never touch the real memory/ folder
from core import hub_care                 # noqa: E402
hub_care.PATH = _tmp.with_name("hub_care.json")
hub_care.say = lambda text: None


def _tool(text):
    s = S.parse(text)
    return (s["type"], s.get("tool"), s.get("args"))


# ── steps ──

def test_steps_ac():
    assert _tool("AC on") == ("tool", "aircon", {"action": "send", "command": "on"})
    assert _tool("turn off the aircon") == ("tool", "aircon", {"action": "send", "command": "off"})
    assert _tool("AC to 24") == ("tool", "aircon", {"action": "send", "temperature": 24})
    assert _tool("set the AC to 26 degrees") == ("tool", "aircon", {"action": "send", "temperature": 26})
    assert _tool("AC cool mode")[2] == {"action": "send", "command": "cool"}


def test_steps_phone_and_pc():
    assert _tool("phone on do not disturb") == ("tool", "phone_control", {"action": "dnd", "on": True})
    assert _tool("phone do not disturb off") == ("tool", "phone_control", {"action": "dnd", "on": False})
    assert _tool("phone silent")[2] == {"action": "ringer", "mode": "silent"}
    assert _tool("alarm 7:15")[2] == {"action": "alarm", "hour": 7, "minute": 15, "label": "Jarvis"}
    assert _tool("phone alarm at 6:30 pm")[2]["hour"] == 18
    assert _tool("lock the pc") == ("tool", "computer_settings", {"action": "lock_screen"})
    assert _tool("pc volume 30")[2] == {"action": "volume_set", "value": "30"}
    assert _tool("study mode") == ("tool", "modes", {"action": "set", "mode": "study"})


def test_steps_music_lights_and_speech():
    assert _tool("pause music") == ("tool", "spotify_control", {"action": "pause"})
    assert _tool("play Lofi Girl on Spotify")[2] == {"action": "play", "query": "Lofi Girl"}
    assert _tool("bedroom light off") == ("tool", "home_assistant", {"action": "turn_off", "target": "bedroom light"})
    assert _tool("turn on the desk lamp")[2] == {"action": "turn_on", "target": "desk lamp"}
    assert _tool("scene movie")[2] == {"action": "scene", "target": "movie"}
    assert S.parse("wait 5 minutes") == {"text": "wait 5 minutes", "type": "wait", "seconds": 300}
    assert S.parse("say Welcome home, sir")["speech"] == "Welcome home, sir"
    assert S.parse("echo say Dinner is ready")["speech"] == "Dinner is ready"
    assert S.parse("alexa routine lights off") == {"text": "alexa routine lights off", "type": "alexa",
                                                    "routine": "lights off"}
    assert S.parse("tell me anything urgent in my email")["type"] == "ask"
    assert S.parse("")["type"] == "ask"


def test_split():
    assert S.split("AC on; phone silent, then lock the pc") == ["AC on", "phone silent", "lock the pc"]
    assert S.split("AC on, phone silent") == ["AC on", "phone silent"]


def test_templates_parse_to_real_steps():
    for name in store.TEMPLATES:
        r = store.from_template(name)
        kinds = {s["type"] for s in r["steps"]}
        assert "tool" in kinds, name


# ── runner ──

def test_runner_order_failures_and_asks():
    steps = [S.parse(t) for t in ["AC on", "wait 2 s", "say hi", "check my email", "lock the pc"]]
    h = runner.FakeHost({"aircon": 'status=failed action=aircon reason="no IR code saved for on" -- This did NOT'})
    res = runner.run(steps, h)
    assert [r["ok"] for r in res] == [False, True, True, True, True]
    assert res[0]["note"] == "no IR code saved for on"
    assert [c[0] for c in h.calls] == ["tool", "sleep", "say", "tool", "ask"]   # asks go last, together
    assert "check my email" in h.calls[-1][1]
    assert "1 of" not in runner.summary("x", res) and "4 of 5" in runner.summary("x", res)


def test_runner_without_a_voice_session():
    res = runner.run([S.parse("say hi"), S.parse("check my email")], runner.FakeHost(session=False))
    assert not res[0]["ok"] and not res[1]["ok"]
    assert "session" in res[1]["note"]


def test_runner_cancel():
    res = runner.run([S.parse("AC on"), S.parse("lock the pc")], runner.FakeHost(), should_stop=lambda: True)
    assert all(r["note"] == "cancelled" for r in res)


# ── presence ──

class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def test_home_network():
    pre = ["192.168.1.0/24"]
    assert P.on_home_network(True, "192.168.1.40", pre)
    assert not P.on_home_network(False, "192.168.1.40", pre)
    assert not P.on_home_network(True, "10.0.0.5", pre)
    assert not P.on_home_network(True, "100.101.1.2", ["100."])     # Tailscale is never home
    assert P.on_home_network(True, "192.168.0.7", ["192.168.0."])
    assert P.prefix_of("192.168.1.23") == "192.168.1.0/24"


def test_presence_debounce():
    c = Clock()
    p = P.Presence(clock=c, leave_after=600, min_away=900)
    assert p.report(True) == [] and p.state == "home"          # first report never fires
    assert p.report(False) == []
    c.t += 300
    assert p.tick() == []                                       # a 5-minute blip is not leaving
    assert p.report(True) == [] and p.state == "home"
    assert p.report(False) == []
    c.t += 601
    assert p.tick() == ["leave"] and p.state == "away"
    assert p.tick() == []
    c.t += 60
    assert p.report(True) == []                                 # back after 11 min: too short to "arrive"
    assert p.report(False) == []
    c.t += 600
    assert p.tick() == ["leave"]
    c.t += 3600
    assert p.report(True) == ["arrive"]
    assert p.report(True) == []


def test_presence_manual():
    c = Clock()
    p = P.Presence(clock=c)
    p.set("away")
    c.t += 3600
    assert p.report(True) == ["arrive"]


# ── store ──

def test_store_find():
    d = {"goodnight": store.from_template("goodnight"), "movie": store.make("movie", "lights off; AC to 24")}
    assert store.find("good night", d) == "goodnight"
    assert store.find("I'm going to sleep", d) == "goodnight"
    assert store.find("movie protocol", d) == "movie"
    assert store.find("unknown thing", d) is None
    assert store.key("I'm home") == "home"


# ── alexa ──

SKILL = "amzn1.ask.skill.test"


def _alexa_body(intent=None, kind="IntentRequest", app=SKILL, ts=None):
    req = {"type": kind, "requestId": "x",
           "timestamp": ts or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if intent:
        req["intent"] = intent
    return json.dumps({"version": "1.0", "context": {"System": {"application": {"applicationId": app}}},
                       "request": req}).encode()


def test_alexa_skill():
    body = _alexa_body({"name": "RunRoutineIntent", "slots": {"routine": {
        "name": "routine", "value": "I'm home", "resolution": {"resolutionsPerAuthority": [
            {"status": {"code": "ER_SUCCESS_MATCH"}, "values": [{"value": {"name": "home"}}]}]}}}})
    code, resp, action = A.handle_skill(body, {}, SKILL, verify=False)
    assert code == 200 and action == {"routine": "home"}
    assert "Running home" in resp["response"]["outputSpeech"]["text"]
    code, _, action = A.handle_skill(_alexa_body({"name": "CommandIntent", "slots": {"query": {"value": "turn the volume up"}}}),
                                     {}, SKILL, verify=False)
    assert action == {"command": "turn the volume up"}
    assert A.handle_skill(body, {}, "amzn1.ask.skill.other", verify=False)[0] == 403
    assert A.handle_skill(body, {}, "", verify=False)[0] == 403
    old = _alexa_body({"name": "AMAZON.StopIntent"}, ts="2020-01-01T00:00:00Z")
    assert A.handle_skill(old, {}, SKILL, verify=False)[0] == 400
    assert A.handle_skill(_alexa_body(kind="LaunchRequest"), {}, SKILL, verify=False)[2] is None
    # Verification on: no signature headers -> refused before anything is read.
    assert A.handle_skill(body, {}, SKILL)[0] == 400


def test_alexa_cert_url_rules():
    ok = "https://s3.amazonaws.com/echo.api/echo-api-cert.pem"
    assert A._cert_url_ok(ok)
    assert A._cert_url_ok("https://s3.amazonaws.com:443/echo.api/../echo.api/echo-api-cert.pem")
    assert A._cert_url_ok("HTTPS://s3.amazonaws.com/echo.api/x.pem")
    for bad in ("http://s3.amazonaws.com/echo.api/x.pem", "https://notamazon.com/echo.api/x.pem",
                "https://s3.amazonaws.com/EcHo.aPi/x.pem", "https://s3.amazonaws.com:563/echo.api/x.pem",
                "https://s3.amazonaws.com/invalid.path/x.pem", "https://s3.amazonaws.com/echo.api/../x.pem"):
        assert not A._cert_url_ok(bad), bad
    assert A.verify_request(b"{}", {"SignatureCertChainUrl": "https://evil.com/echo.api/x",
                                    "Signature-256": "abc"}) == "certificate URL is not Amazon's"


def test_alexa_signature_with_a_test_chain():
    """The signature check itself, with a self-made 'Amazon' certificate the verifier is told to trust."""
    import base64
    import datetime as dt
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.x509.oid import NameOID
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "echo-api.amazon.com")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("echo-api.amazon.com")]), critical=False)
            .sign(key, hashes.SHA256()))
    body = _alexa_body({"name": "AMAZON.StopIntent"})
    sig = base64.b64encode(key.sign(body, padding.PKCS1v15(), hashes.SHA256())).decode()
    url = "https://s3.amazonaws.com/echo.api/test-cert.pem"
    A._cert_cache.pop(url, None)
    real_verify_chain = A._verify_chain
    A._verify_chain = lambda certs, when: None            # a self-signed cert has no public root; trust it here
    try:
        from cryptography.hazmat.primitives.serialization import Encoding
        fetch = lambda u: cert.public_bytes(Encoding.PEM)  # noqa: E731
        hdr = {"SignatureCertChainUrl": url, "Signature-256": sig}
        assert A.verify_request(body, hdr, fetch=fetch) == ""
        assert A.verify_request(body + b" ", hdr, fetch=fetch).startswith("signature check failed")
    finally:
        A._verify_chain = real_verify_chain
        A._cert_cache.pop(url, None)
    # And the real chain check refuses a certificate no public root signed.
    try:
        A._verify_chain([cert], now.replace(tzinfo=None))
        raised = False
    except Exception:
        raised = True
    assert raised


def test_voice_monkey():
    sent = []

    class R:
        status_code = 200

    def post(url, json=None, timeout=None):
        sent.append((url, json))
        return R()

    out = A.announce("Dinner is ready", "tok", "echo-kitchen", post=post)
    assert out.startswith("status=unverified") and sent[-1] == (A.VM_API + "/announce", {
        "token": "tok", "device": "echo-kitchen", "speech": "Dinner is ready"})
    pairs = A.parse_pairs("Lights Off = lights-trigger, fan=fan-trigger")
    assert pairs == {"lights off": "lights-trigger", "fan": "fan-trigger"}
    assert A.trigger("lights off", "tok", pairs, post=post).startswith("status=unverified")
    assert sent[-1][1]["device"] == "lights-trigger"
    assert A.trigger("garage", "tok", pairs, post=post).startswith("status=failed")
    assert A.announce("hi", "", "", post=post).startswith("status=failed")


# ── service (the routine actually running, with a fake host) ──

def _service():
    from core.home import service
    service.setting = lambda k, d=None: {"ir_in_room": False, "presence": True,
                                         "home_networks": "192.168.1.0/24", "webhook_key": "k3y"}.get(k, d)
    return service


def _fake_factory(log):
    def make(cancel):
        h = runner.FakeHost()
        log.append(h)
        h.sleep = lambda s: None
        return h
    return make


def test_service_runs_starter_and_skips_ac_on_presence():
    svc = _service()
    _tmp.unlink(missing_ok=True)
    hosts = []
    r = svc.run_routine("I'm home", source="voice", host_factory=_fake_factory(hosts), wait=5)
    assert r["ok"] and r["name"] == "home" and r["results"][0]["ok"]
    assert ("tool", "aircon", {"action": "send", "command": "on"}) in hosts[-1].calls
    assert "home" in store.load()                                      # first use saved it, ready to edit
    r = svc.run_routine("home", source="arrive", host_factory=_fake_factory(hosts), wait=5)
    assert not any(c[1] == "aircon" for c in hosts[-1].calls if c[0] == "tool")
    assert r["skipped"] == ["AC on"] and "AC remote" in r["results"][-1]["note"]
    assert store.load()["home"]["runs"] == 2


def test_service_webhook_and_presence_flow():
    svc = _service()
    _tmp.unlink(missing_ok=True)
    assert svc.webhook("wrong", "goodnight")[0] == 401
    assert svc.webhook("", "goodnight")[0] == 401
    fired = []
    real = svc.run_routine
    svc.run_routine = lambda name, source="voice", **kw: fired.append((name, source)) or {"ok": True}
    try:
        assert svc.webhook("k3y", "goodnight")[0] == 200
        d = {"leaving": store.from_template("leaving")}
        store.save(d)
        c = Clock()
        svc._presence = P.Presence(clock=c)
        svc.on_network(True, "192.168.1.50")
        svc.on_network(False, "")
        c.t += P.LEAVE_AFTER + 1
        svc.tick(now=c.t)
        assert ("leaving", "leave") in fired
    finally:
        svc.run_routine = real


def test_service_time_trigger_and_late_skip():
    svc = _service()
    _tmp.unlink(missing_ok=True)
    r = store.from_template("goodnight")
    r["at"] = "23:30"
    store.save({"goodnight": r})
    fired = []
    real = svc.run_routine
    svc.run_routine = lambda name, source="voice", **kw: fired.append((name, source)) or {"ok": True}
    try:
        svc._next.clear()
        base = datetime(2026, 12, 10, 23, 0).astimezone().timestamp()
        svc.tick(now=base)                                   # learns the next time
        due = svc._next["goodnight"]
        assert datetime.fromtimestamp(due).strftime("%H:%M") == "23:30"
        svc.tick(now=due + 30)
        assert fired == [("goodnight", "time")]
        svc._next["goodnight"] = due
        svc.tick(now=due + 3600)                             # PC was asleep: skipped, not run an hour late
        assert fired == [("goodnight", "time")]
    finally:
        svc.run_routine = real


def test_plugin_edits():
    _service()
    _tmp.unlink(missing_ok=True)
    from plugins import home_routines as H
    out = H.run({"action": "create", "name": "movie", "steps": "lights off; AC to 24; phone silent; dim the vibes"})
    assert out.startswith("status=done") and "handed_to_jarvis=1" in out
    assert H.run({"action": "remove_step", "name": "movie", "step": "phone silent"}).startswith("status=done")
    assert len(store.load()["movie"]["steps"]) == 3
    assert H.run({"action": "add_step", "name": "goodnight", "steps": "alarm 7:30"}).startswith("status=done")
    assert store.load()["goodnight"]["steps"][-1]["args"]["hour"] == 7
    out = H.run({"action": "set_time", "name": "goodnight", "at": "23:30", "days": "weekdays"})
    assert "at=23:30" in out and store.load()["goodnight"]["days"] == [1, 2, 3, 4, 5]
    out = H.run({"action": "set_trigger", "name": "movie", "on": "leave"})
    assert "AC steps are skipped" in out
    assert H.run({"action": "run", "name": "nonsense"}).startswith("status=failed")
    assert "home" in H.run({"action": "list"})
    assert H.run({"action": "remove_step", "name": "movie", "step": "nothing like it"}).startswith("status=ask")


if __name__ == "__main__":
    fails = 0
    for n, fn in sorted((n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)):
        try:
            fn()
            print(f"ok    {n}")
        except Exception as e:
            fails += 1
            import traceback
            traceback.print_exc()
            print(f"FAIL  {n}: {e}")
    print(f"\n{'all passed' if not fails else f'{fails} failed'}")
    sys.exit(1 if fails else 0)
