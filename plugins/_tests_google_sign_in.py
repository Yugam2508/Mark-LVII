"""Offline tests for signing in to Google, and for what is said when Google says no.

    python -m plugins._tests_google_sign_in

A small web server on this PC plays Google's token service and the "browser" answers by itself,
so the real sign-in code of the Google libraries runs. Nothing leaves the PC.
"""
from __future__ import annotations

import datetime as dt
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import traceback
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

import googleapiclient.discovery as discovery
from google.auth.exceptions import RefreshError, TransportError
from google.oauth2 import credentials as gcreds
from googleapiclient.errors import HttpError
from googleapiclient.http import HttpMockSequence
from httplib2 import Response

from core import addons                                                    # noqa: E402
from plugins import _google_auth as g, _life_store as store                # noqa: E402

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp
g.CONFIG_DIR, g.TOKEN_FILE = _tmp / "config", _tmp / "config" / "token_google.json"
SETTINGS: dict = {}
g.get_plugin_setting = lambda ns, key, default=None: SETTINGS.get(key, default)
g.libraries_installed = lambda: True
ALL = [s for f in ("gmail", "calendar", "tasks") for s in g.FEATURES[f][0]]
GOOGLE = {"tick": lambda asked: asked, "answer": "code", "asked": []}
SECRET = "refresh-SECRET"


class TokenServer(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        body = json.dumps({"access_token": "access-SECRET", "refresh_token": SECRET, "expires_in": 3599, "token_type": "Bearer",
                           "scope": " ".join(GOOGLE["tick"](GOOGLE["asked"]))}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


_server = http.server.HTTPServer(("127.0.0.1", 0), TokenServer)
threading.Thread(target=_server.serve_forever, daemon=True).start()


class Browser:
    """Opens Google's page and answers like a person would."""
    def open(self, url, **k):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        GOOGLE["asked"], GOOGLE["query"] = q["scope"][0].split(), q
        said = {"code": "c0de"} if GOOGLE["answer"] == "code" else {"error": "access_denied"}
        back = q["redirect_uri"][0] + "?" + urllib.parse.urlencode({**said, "state": q["state"][0]})
        no_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        threading.Thread(target=lambda: no_proxy.open(back, timeout=10).read(), daemon=True).start()
        return True


webbrowser.get = lambda *a: Browser()


def http_error(status, reason="", message="no", details=None):
    err = {"code": status, "message": message, "errors": [{"reason": reason}]}
    if details:
        err["details"] = [{"reason": details}]
    return HttpError(Response({"status": status}), json.dumps({"error": err}).encode(), uri="https://x/?q=from:secret-friend")


class Api:
    """Answers every call with {} or, for a broken one, with an error."""
    broken: dict = {}

    def __init__(self, name):
        self.name = name

    def __getattr__(self, _):
        return lambda *a, **k: self

    def execute(self, **k):
        if self.name in Api.broken:
            raise Api.broken[self.name]
        return {"emailAddress": "me@example.com"}


def fresh(**settings):
    g.CONFIG_DIR.mkdir(exist_ok=True)
    for p in g.CONFIG_DIR.iterdir():
        p.unlink()
    SETTINGS.clear()
    SETTINGS.update(settings)
    g._dead.clear()
    Api.broken = {}
    GOOGLE.update(tick=lambda asked: asked, answer="code", asked=[])
    os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"                         # the pretend token service has no certificate
    discovery.build = lambda name, *a, **k: Api(name)
    client_file("installed")


def client_file(kind, name="client_secret_1.json"):
    (g.CONFIG_DIR / name).write_text(json.dumps({kind: {
        "client_id": "id", "client_secret": "client-SECRET", "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": f"http://127.0.0.1:{_server.server_port}/token", "redirect_uris": ["http://localhost"]}}), encoding="utf-8")


def saved(scopes=ALL, minutes=-5, signed_in=None):
    """A sign-in on disk whose hour is over, so it has to be refreshed."""
    g.TOKEN_FILE.write_text(json.dumps({
        "token": "t", "refresh_token": SECRET, "client_id": "id", "client_secret": "s", "scopes": list(scopes),
        "expiry": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "jarvis": {"signed_in": signed_in or "2026-01-01", "account": "me@example.com"}}), encoding="utf-8")


def refresh(result):
    """What Google answers to a refresh: an error, or the permissions it still gives."""
    calls = []

    def grant(*a, **k):
        calls.append(1)
        if isinstance(result, Exception):
            raise result
        later = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=1)
        return "new", SECRET, later, {"scope": " ".join(result)}, None
    gcreds.reauth.refresh_grant = grant
    return calls


# ── the first sign-in ─────────────────────────────────────────────────────────

def test_first_sign_in_asks_only_for_what_is_switched_on():
    fresh()
    ok, text = g.connect({})
    assert ok and "me@example.com" in text, text
    assert set(GOOGLE["asked"]) == set(ALL) and not any("drive" in s for s in GOOGLE["asked"])
    assert g.has_access("gmail") and not g.has_access("files")
    assert "OAUTHLIB_RELAX_TOKEN_SCOPE" not in os.environ
    fresh()
    g.connect({"allow_gmail": False, "allow_tasks": False, "allow_calendar": True})
    assert GOOGLE["asked"] == g.FEATURES["calendar"][0]


def test_a_box_left_unticked_is_kept_and_named():
    fresh()
    GOOGLE["tick"] = lambda asked: [s for s in asked if "gmail" not in s]
    ok, text = g.connect({})
    assert not ok and "You left out email" in text and "calendar" in text, text
    assert g.has_access("calendar") and not g.has_access("gmail"), "what was granted counts, not what was asked"
    assert g.service("gmail", "v1") is None and "permission for your email" in g.why("gmail")


def test_saying_no_keeps_the_old_sign_in():
    fresh()
    saved(minutes=30)
    before = g.TOKEN_FILE.read_text()
    GOOGLE["answer"] = "no"
    ok, text = g.connect({})
    assert not ok and "said no" in text and g.TOKEN_FILE.read_text() == before, text


def test_a_switched_off_api_shows_at_once():
    fresh()
    Api.broken = {"tasks": http_error(403, "accessNotConfigured", "Google Tasks API has not been used in project 1 before")}
    ok, text = g.connect({})
    assert not ok and "Google Tasks API is switched off" in text and "Library" in text, text


def test_a_wrong_client_file_is_named():
    fresh()
    client_file("web")
    ok, text = g.connect({})
    assert not ok and "Desktop app" in text and not GOOGLE["asked"], text


def test_a_path_from_the_other_pc_does_not_matter():
    fresh(client_secret_path="C:/Users/other/client_secret_9.json")
    assert g.find_client_secret() == g.CONFIG_DIR / "client_secret_1.json"


def test_drive_stays_on_for_someone_who_had_it():
    fresh()
    saved(ALL + g.FEATURES["files"][0], minutes=30)
    assert "files" in g._wanted({}) and "files" not in g._wanted({"allow_files": False})
    assert g._switch("files", "")["default"] is True


def test_the_same_account_is_offered_again():
    fresh()
    saved(minutes=30)
    g.connect({})
    assert GOOGLE["query"]["login_hint"] == ["me@example.com"]


# ── when it stops working ─────────────────────────────────────────────────────

def test_expired_is_one_plain_sentence_and_google_is_not_asked_again_at_once():
    fresh()
    saved()
    calls = refresh(RefreshError("invalid_grant: Token has been expired or revoked.", {"error": "invalid_grant"}))
    assert g.load_credentials() is None and g.service("gmail", "v1") is None
    text = g.why("gmail")
    assert "signed Jarvis out" in text and "sign in to Google again" in text and "invalid_grant" not in text, text
    assert "week" not in text and len(calls) == 1
    refresh(ALL)
    saved(minutes=-1)                                                       # a new sign-in counts straight away
    os.utime(g.TOKEN_FILE, ns=(1, 1))
    assert g.problem("gmail") == ""


def test_the_seven_day_limit_is_recognised():
    fresh()
    saved(signed_in=(dt.date.today() - dt.timedelta(days=7)).isoformat())
    refresh(RefreshError("invalid_grant: Token has been expired or revoked."))
    assert "Testing" in g.why("gmail") and "Publish app" in g.why("gmail")


def test_no_internet_is_not_called_signed_out():
    fresh()
    saved()
    for e in (TransportError("no route"), RefreshError("internal_failure", retryable=True)):
        refresh(e)
        try:
            g.load_credentials()
            raise AssertionError("must say so")
        except g.Trouble as t:
            assert t.code == "offline"
        assert "signed" not in g.why("gmail")
    refresh(ALL)
    assert g.problem("gmail") == "", "and it works again by itself"


def test_a_refresh_keeps_the_notes_and_what_is_really_granted():
    fresh()
    saved()
    refresh(ALL[:1])
    assert g.has_access("gmail") and not g.has_access("calendar")
    d = json.loads(g.TOKEN_FILE.read_text())
    assert d["jarvis"]["account"] == "me@example.com" and d["scopes"] == ALL[:1]


def test_drive_says_what_to_say():
    fresh()
    saved(minutes=30)
    text = g.why("files")
    assert 'sign in to Google for Google Drive' in text and "expired" not in text, text


def test_every_answer_from_google_becomes_a_plain_sentence():
    fresh()
    for e, code, words in (
            (http_error(401, "authError"), "expired", "sign-in"),
            (http_error(429), "busy", "few minutes"),
            (http_error(403, "userRateLimitExceeded"), "busy", "email"),
            (http_error(403, "x", details="ACCESS_TOKEN_SCOPE_INSUFFICIENT"), "permission", "email"),
            (http_error(403, "forbidden", details="SERVICE_DISABLED"), "api_off", "Gmail API"),
            (http_error(403, "domainPolicy"), "admin", "administrator"),
            (http_error(404, "notFound"), "missing", "deleted"),
            (http_error(503, "backendError"), "offline", "few minutes"),
            (ConnectionResetError("10054"), "offline", "internet"),
            (RefreshError("invalid_grant: Bad Request"), "expired", "signed Jarvis out"),
            (RefreshError("deleted_client: The OAuth client was deleted."), "client", "client file"),
            (ValueError("my own mistake"), "other", "my own mistake")):
        t = g.explain(e, "gmail")
        assert t.code == code and words in str(t), (e, t.code, str(t))
        assert "secret-friend" not in str(t), "the search in the address isn't repeated"


def test_reading_waits_for_a_busy_google_and_sending_never_repeats():
    fresh()
    saved(minutes=30)
    import googleapiclient.http as gh
    keep, gh._retry_request.__globals__["time"] = gh.time, type("T", (), {"sleep": staticmethod(lambda s: None), "time": gh.time.time})
    try:
        Patient = g._patient()
        busy = ({"status": "429"}, "{}")
        seq = HttpMockSequence([busy, busy, ({"status": "200"}, '{"n": 1}')])
        assert Patient(seq, lambda r, c: json.loads(c), "https://x", method="GET").execute() == {"n": 1}
        seq = HttpMockSequence([busy, ({"status": "200"}, '{"n": 1}')])
        try:
            Patient(seq, lambda r, c: c, "https://x", method="POST", body="{}").execute()
            raise AssertionError("sent twice")
        except HttpError:
            pass
    finally:
        gh._retry_request.__globals__["time"] = keep


# ── what the user hears ───────────────────────────────────────────────────────

def _signed_out():
    fresh()
    saved()
    refresh(RefreshError("invalid_grant: Token has been expired or revoked."))


def test_no_tool_says_there_is_no_email():
    from plugins import calendar_control, daily_briefing as db, gmail_control, google_drive, night_review, renewals, sitrep, todo_list
    _signed_out()
    for r in (gmail_control.run({"action": "list"}), calendar_control.run({"action": "list"}), todo_list.run({"action": "list"}),
              google_drive.run({"action": "recent"}), renewals.run({"action": "scan"})):
        assert "status=failed" in r and "signed Jarvis out" in r, r
    assert "signed Jarvis out" in sitrep.src_inbox()[0][2]
    assert "signed Jarvis out" in night_review._gather()["Google"][0]
    db.weather, db._extras, db.research.headline = (lambda: ""), (lambda *a: []), (lambda: "")
    day = db.compose()
    assert len(day["data"].splitlines()) == 1 and day["data"].startswith("Google: "), day
    assert "couldn't look" in db.briefing_prompt(day)
    g.TOKEN_FILE.unlink()
    assert not db.compose()["data"], "someone who never connected Google isn't told every morning"


def test_the_alerts_say_it_and_do_not_go_quiet():
    from plugins import proactive_alerts as pa
    told = []
    pa.addons.notify = lambda title, text, ins="", **k: told.append((text, k)) or "said"
    pa._cfg = lambda: {"enabled": True}
    _signed_out()
    assert pa.check_once() and "signed Jarvis out" in told[0][0] and told[0][1]["key"] == "google-sign-in:expired"
    told.clear()
    refresh(TransportError("no route"))
    g._dead.clear()
    assert not pa.check_once() and not told and "can't reach" in pa._status["last_error"], "no internet passes by itself"
    assert "status=failed" in pa.run({"action": "check_now"})


def test_sign_in_by_voice_adds_a_permission():
    from plugins import gmail_control
    from memory import config_manager
    fresh()
    saved(minutes=30)
    said, kept, done = [], [], threading.Event()
    addons.say = lambda t: said.append(t) or done.set() or True
    keep, config_manager.save_plugin_config = config_manager.save_plugin_config, lambda ns, v: kept.append(v)
    try:
        r = gmail_control.run({"action": "sign_in", "feature": "drive"})
        assert "status=started" in r, r
        assert done.wait(15)
    finally:
        config_manager.save_plugin_config = keep
    assert "worked" in said[0] and kept == [{"allow_files": True}] and g.has_access("files"), said


# ── the sign-in stays on this PC ──────────────────────────────────────────────

def test_secrets_stay_out_of_words_logs_sync_and_git():
    import contextlib
    import io
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        fresh()
        _, text = g.connect({})
        saved()
        refresh(RefreshError("invalid_grant: Bad Request"))
        words = text + g.why("gmail") + str(g.trouble("gmail", "calendar"))
    assert "SECRET" not in out.getvalue() + words
    if os.name != "nt":
        g.connect({})
        assert g.TOKEN_FILE.stat().st_mode & 0o077 == 0, "only this user may read it"
    root = Path(__file__).resolve().parent.parent
    names = ["config/token_google.json", "config/token_google.new.json", "config/client_secret_1.json", "client_secret_1.json"]
    if (root / ".git").exists():
        r = subprocess.run(["git", "-C", str(root), "check-ignore", "--no-index", *names], capture_output=True, text=True)
        assert r.stdout.split() == names, r
    for f in ("plugins/device_sync.py", "core/gitsync.py"):
        assert "token_google" not in (root / f).read_text(encoding="utf-8")
    from core import path_guard
    assert path_guard.why_not(root / "config" / "token_google.json")


if __name__ == "__main__":
    passed = failed = 0
    for _name, _fn in list(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            try:
                _fn()
                passed += 1
                print("  PASS ", _name)
            except Exception:
                failed += 1
                print("  FAIL ", _name)
                traceback.print_exc()
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
