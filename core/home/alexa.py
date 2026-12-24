"""
core/home/alexa.py — Jarvis and the Amazon Echo, both ways.

JARVIS → ECHO  (through Voice Monkey, voicemonkey.io: an Alexa skill with a web API)
    announce(text)     the Echo says it ("dinner is ready" in the kitchen, a goodnight from the hub)
    trigger(name)      fires an Alexa routine, so anything Alexa controls (Alexa plugs and lights, a
                       Fire TV, music on the Echo) can be a step in a Jarvis routine.
    Settings (⚙ → PLUGIN SETTINGS → HOME ROUTINES): the Voice Monkey token, the Echo's device id, and
    "routine name = trigger device id" pairs.

ECHO → JARVIS  (a private Alexa skill, "Alexa, tell Jarvis goodnight")
    handle_skill() answers Alexa's request: it checks that the request really is from Amazon (signature,
    certificate chain, timestamp) and is for YOUR skill (its id), then says which routine to run or which
    command to pass on. The skill's endpoint must be public HTTPS; Tailscale Funnel on just that one path
    does it (docs/HOME.md has the steps). Amazon cannot use an Echo as a raw microphone for other software,
    so this "ask Jarvis" skill is how the Echo talks to Jarvis.

Standard library + requests + cryptography (both already in requirements.txt).
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

VM_API = "https://api-v3.voicemonkey.io"
MAX_SKEW = 150                       # seconds; what Amazon tells skills to allow
_cert_cache: dict[str, tuple[float, object]] = {}
_cert_lock = threading.Lock()


def _done(action: str, **facts) -> str:
    from core import outcome
    return outcome.done(action, **facts)


def _failed(action: str, reason: str) -> str:
    from core import outcome
    return outcome.failed(action, reason)


# ── Jarvis → Echo ────────────────────────────────────────────────────────────

def parse_pairs(text) -> dict[str, str]:
    """'goodnight = vm-abc, lights = vm-def' (or a dict) -> {'goodnight': 'vm-abc', 'lights': 'vm-def'}."""
    if isinstance(text, dict):
        return {str(k).strip().lower(): str(v).strip() for k, v in text.items() if str(v).strip()}
    out = {}
    for part in re.split(r"[,\n;]+", str(text or "")):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() and v.strip():
                out[" ".join(k.lower().split())] = v.strip()
    return out


def announce(text: str, token: str, device: str, post=None) -> str:
    if not (token and device):
        return _failed("echo_say", "Voice Monkey isn't set up: add its token and the Echo's device id in "
                                   "⚙ → PLUGIN SETTINGS → HOME ROUTINES")
    if not str(text or "").strip():
        return _failed("echo_say", "nothing to say")
    return _vm(post, "/announce", {"token": token, "device": device, "speech": str(text)[:1000]}, "echo_say")


def trigger(name: str, token: str, pairs: dict[str, str], post=None) -> str:
    if not token:
        return _failed("alexa_routine", "Voice Monkey isn't set up: add its token in ⚙ → PLUGIN SETTINGS → HOME ROUTINES")
    k = " ".join(str(name or "").lower().split())
    dev = pairs.get(k) or next((v for n, v in pairs.items() if k and (k in n or n in k)), "")
    if not dev:
        have = ", ".join(sorted(pairs)) or "none"
        return _failed("alexa_routine", f"no Alexa routine trigger called '{name}' (set up: {have})")
    return _vm(post, "/trigger", {"token": token, "device": dev}, "alexa_routine")


def _vm(post, path: str, body: dict, action: str) -> str:
    try:
        if post is None:
            import requests
            post = requests.post
        r = post(VM_API + path, json=body, timeout=10)
        code = getattr(r, "status_code", 0)
        if 200 <= code < 300:
            # Voice Monkey answers once Amazon has the request; whether the Echo spoke can't be seen from here.
            from core import outcome
            return outcome.unverified(action, "Voice Monkey accepted it; the Echo doesn't report back")
        text = ""
        try:
            text = str(r.json().get("message") or r.text)[:160]
        except Exception:
            text = str(getattr(r, "text", ""))[:160]
        return _failed(action, f"Voice Monkey said {code}: {text}")
    except Exception as e:
        return _failed(action, f"couldn't reach Voice Monkey: {e}"[:180])


# ── Echo → Jarvis: the Alexa skill ───────────────────────────────────────────

def _cert_url_ok(url: str) -> bool:
    """Amazon's rules for SignatureCertChainUrl."""
    try:
        u = urlparse(url)
    except Exception:
        return False
    path = re.sub(r"/+", "/", u.path or "")
    parts = []
    for seg in path.split("/"):
        if seg == "..":
            if parts:
                parts.pop()
        elif seg and seg != ".":
            parts.append(seg)
    return (u.scheme.lower() == "https" and (u.hostname or "").lower() == "s3.amazonaws.com"
            and (u.port in (None, 443)) and parts[:1] == ["echo.api"])


def _load_chain(url: str, fetch=None):
    now = time.time()
    with _cert_lock:
        hit = _cert_cache.get(url)
        if hit and now - hit[0] < 3600:
            return hit[1]
    if fetch is None:
        import requests
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        pem = resp.content
    else:
        pem = fetch(url)
    from cryptography import x509
    certs = x509.load_pem_x509_certificates(pem)
    with _cert_lock:
        _cert_cache[url] = (now, certs)
    return certs


def _verify_chain(certs, now: datetime) -> None:
    """Leaf for echo-api.amazon.com, chaining to a public root. Raises on any problem."""
    from cryptography import x509
    from cryptography.x509 import DNSName
    from cryptography.x509.verification import PolicyBuilder, Store
    try:
        import certifi
        import warnings
        with warnings.catch_warnings():              # one old root in the bundle has a zero serial number
            warnings.simplefilter("ignore")
            with open(certifi.where(), "rb") as f:
                roots = x509.load_pem_x509_certificates(f.read())
    except Exception as e:
        raise ValueError(f"no root certificates to check Amazon's chain against: {e}")
    verifier = PolicyBuilder().store(Store(roots)).time(now).build_server_verifier(DNSName("echo-api.amazon.com"))
    verifier.verify(certs[0], certs[1:])


def verify_request(body: bytes, headers: dict, now: float | None = None, fetch=None) -> str:
    """'' when the request is really from Alexa, else why not."""
    h = {str(k).lower(): v for k, v in (headers or {}).items()}
    url = h.get("signaturecertchainurl", "")
    sig = h.get("signature-256", "")
    if not url or not sig:
        return "missing signature headers"
    if not _cert_url_ok(url):
        return "certificate URL is not Amazon's"
    try:
        certs = _load_chain(url, fetch)
        when = datetime.fromtimestamp(now if now is not None else time.time(), timezone.utc).replace(tzinfo=None)
        _verify_chain(certs, when)
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        certs[0].public_key().verify(base64.b64decode(sig), body, padding.PKCS1v15(), hashes.SHA256())
    except Exception as e:
        return f"signature check failed: {type(e).__name__}"
    return ""


def _speech(text: str, end: bool = True, reprompt: str = "") -> dict:
    out = {"version": "1.0", "response": {"outputSpeech": {"type": "PlainText", "text": text[:600]},
                                          "shouldEndSession": end}}
    if reprompt:
        out["response"]["reprompt"] = {"outputSpeech": {"type": "PlainText", "text": reprompt}}
    return out


def _slot(intent: dict, name: str) -> str:
    slot = ((intent.get("slots") or {}).get(name) or {})
    # A custom slot value resolves to its canonical name ("I'm home" -> "home") when Alexa matched it.
    for res in ((slot.get("resolution") or {}).get("resolutionsPerAuthority") or []):
        vals = res.get("values") or []
        if (res.get("status") or {}).get("code") == "ER_SUCCESS_MATCH" and vals:
            return str(vals[0]["value"]["name"])
    return str(slot.get("value") or "")


def handle_skill(body: bytes, headers: dict, skill_id: str, verify: bool = True,
                 now: float | None = None, fetch=None) -> tuple[int, dict, dict | None]:
    """Answer one Alexa request.

    Returns (http status, Alexa response JSON, what to do) where what to do is None,
    {"routine": name} or {"command": text}. The caller does it (in the background: Alexa waits 8 s at most)
    and the Echo says the reply straight away.
    """
    if not skill_id:
        return 403, {"error": "the Alexa skill id isn't set in Jarvis"}, None
    if verify:
        why = verify_request(body, headers, now, fetch)
        if why:
            return 400, {"error": why}, None
    try:
        req = json.loads(body.decode("utf-8"))
    except Exception:
        return 400, {"error": "not JSON"}, None
    app_id = (((req.get("context") or {}).get("System") or {}).get("application") or {}).get("applicationId") \
        or ((req.get("session") or {}).get("application") or {}).get("applicationId", "")
    if app_id != skill_id:
        return 403, {"error": "request is for a different skill"}, None
    r = req.get("request") or {}
    try:
        ts = datetime.fromisoformat(str(r.get("timestamp", "")).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 400, {"error": "bad timestamp"}, None
    if abs((now if now is not None else time.time()) - ts) > MAX_SKEW:
        return 400, {"error": "stale request"}, None

    kind = r.get("type")
    if kind == "LaunchRequest":
        return 200, _speech("Jarvis here. Which routine?", end=False, reprompt="Say a routine, like goodnight."), None
    if kind == "SessionEndedRequest":
        return 200, {"version": "1.0", "response": {}}, None
    if kind != "IntentRequest":
        return 200, _speech("Sorry, I can't do that."), None
    intent = r.get("intent") or {}
    name = intent.get("name", "")
    if name in ("AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.NavigateHomeIntent"):
        return 200, _speech("Okay."), None
    if name == "AMAZON.HelpIntent":
        return 200, _speech("Say a Jarvis routine, like goodnight or I'm home, or say: tell Jarvis to, "
                            "and what you want done.", end=False, reprompt="Which routine?"), None
    if name == "RunRoutineIntent":
        routine = _slot(intent, "routine").strip()
        if not routine:
            return 200, _speech("Which routine?", end=False, reprompt="Which routine?"), None
        return 200, _speech(f"Running {routine}."), {"routine": routine}
    if name == "CommandIntent":
        q = _slot(intent, "query").strip()
        if not q:
            return 200, _speech("What should I tell Jarvis?", end=False), None
        return 200, _speech("Passing it to Jarvis."), {"command": q}
    return 200, _speech("Sorry, I didn't catch that. Say a routine, like goodnight."), None
