"""
plugins/_google_auth.py — one Google sign-in shared by the Gmail and Calendar plugins.

A file starting with "_" is a helper, not a skill: the plugin loader skips it and
the plugins beside it import it.

HOW SIGN-IN WORKS
    Google only lets an app read your mail or calendar after you approve it in a
    browser. That needs an "OAuth client", which you create once, for free, in the
    Google Cloud Console (the plugin settings panel links the steps):

      1. The client file you download from Google ("client_secret_....json") goes
         in the `config/` folder, or its path goes in ⚙ → PLUGIN SETTINGS.
      2. Pressing CONNECT GOOGLE opens your browser; you approve once.
      3. The approval is saved as `config/token_google.json` and refreshed by
         itself from then on. Delete that file to sign out.

    Both files are covered by .gitignore (`**/client_secret*.json`,
    `**/token*.json`), so a fork or a pull request cannot publish them.

ONE SIGN-IN, ONLY THE PERMISSIONS YOU SWITCHED ON
    Email, calendar and to-dos are asked for by default. Drive (which can read every
    file) and Docs are asked for only once switched on. Google doesn't let a desktop app
    add a permission to an earlier sign-in, so adding one means signing in once more.
    `gmail.modify` is the narrowest Gmail scope that can also send; it cannot
    permanently delete mail.

WHEN GOOGLE SAYS NO
    problem(api)     "" when everything is fine, otherwise one plain sentence and the way out
    explain(e, api)  the same for an error that came back from a call
    trouble(*apis)   for lists and briefings: what must be said instead of "nothing there"
    service() gives None when the sign-in or the permission is missing (say why(api)), and
    raises Trouble, with such a sentence, when Google can't be reached.

WHY THE GOOGLE LIBRARIES ARE IMPORTED INSIDE FUNCTIONS
    Plugin discovery executes every file in plugins/ at every launch. Importing
    googleapiclient at module scope would add its import time to every start-up
    for people who never use Gmail. They load on first use instead.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import socket
import ssl
import threading
from pathlib import Path

from memory.config_manager import CONFIG_DIR, get_plugin_setting

NAMESPACE = "google"
TOKEN_FILE = CONFIG_DIR / "token_google.json"

_URL = "https://www.googleapis.com/auth/"
_FILE, _READ_ALL = _URL + "drive.file", _URL + "drive.readonly"

# What can be switched on in the settings: the permissions behind it, and its name in a sentence.
FEATURES = {
    "gmail": ([_URL + "gmail.modify"], "email"),
    "calendar": ([_URL + "calendar.events"], "calendar"),
    "tasks": ([_URL + "tasks"], "to-do list"),
    "files": ([_READ_ALL, _FILE], "Google Drive"),            # find and read any file
    "docs": ([_FILE], "Google Docs and Sheets"),              # only what Jarvis made itself
}
_FIRST = ("gmail", "calendar", "tasks")                       # asked for unless switched off

# What each API needs. "drive" is for features that only touch files Jarvis made.
NEEDS = {**{k: v[0] for k, v in FEATURES.items()}, "drive": [_FILE], "sheets": [_FILE]}
_FEATURE_OF = {"drive": "docs", "sheets": "docs"}
_CONSOLE = {"gmail": "Gmail API", "calendar": "Google Calendar API", "tasks": "Google Tasks API",
            "drive": "Google Drive API", "files": "Google Drive API", "docs": "Google Docs API",
            "sheets": "Google Sheets API"}

AGAIN = 'say "sign in to Google again", or press CONNECT GOOGLE in ⚙ → PLUGIN SETTINGS → GOOGLE'
SETUP_STEPS = (
    "Google is not connected on this PC. Open ⚙ → PLUGIN SETTINGS → GOOGLE and press "
    "CONNECT GOOGLE. The first time, you need a free OAuth client file from "
    "console.cloud.google.com (docs/ADDONS.md, section 2, has the steps)."
)
NEEDS_YOU = ("expired", "client", "permission", "api_off", "admin")    # nothing gets better by waiting


class Trouble(RuntimeError):
    """Why Google can't be used right now, as a sentence for the user. `code` says which kind:
    libraries, setup, expired, client, permission, api_off, admin, busy, offline, missing, other."""
    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


# googleapiclient service objects are not thread-safe, and tools run on worker
# threads; only the credential refresh is shared, so only it is locked.
_lock = threading.Lock()


def libraries_installed() -> bool:
    import importlib.util
    return all(importlib.util.find_spec(m) is not None
               for m in ("googleapiclient", "google_auth_oauthlib"))


def find_client_secret() -> Path | None:
    """The OAuth client file: the path set in settings, else the newest one in config/."""
    configured = str(get_plugin_setting(NAMESPACE, "client_secret_path", "") or "").strip()
    if configured and Path(configured).expanduser().is_file():
        return Path(configured).expanduser()          # a path from the other PC may not exist here
    found = sorted(CONFIG_DIR.glob("client_secret*.json"), key=lambda p: p.stat().st_mtime)
    return found[-1] if found else None


# ── the saved sign-in ─────────────────────────────────────────────────────────

_dead: dict = {}        # {"stamp", "until", "trouble"}: a sign-in Google refused, so it isn't asked every few minutes


def _saved() -> dict:
    try:
        d = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _stamp():
    try:
        return TOKEN_FILE.stat().st_mtime_ns
    except OSError:
        return None


def _save(creds, **more) -> None:
    """Written in one step and readable only by this user. Keeps what was granted, not what was asked."""
    old = _saved()
    data = {**json.loads(creds.to_json()), "jarvis": {**(old.get("jarvis") or {}), **more}}
    granted = getattr(creds, "granted_scopes", None)
    if granted:
        data["scopes"] = granted.split() if isinstance(granted, str) else list(granted)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = TOKEN_FILE.with_name(TOKEN_FILE.stem + ".new.json")          # git ignores it like the file itself
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, TOKEN_FILE)


def _refused(e) -> Trouble:
    """What a refresh that failed means. Google's words: 'invalid_grant: Token has been expired or revoked.'"""
    text = str(e)
    if getattr(e, "retryable", False):
        return Trouble("offline", "Google's sign-in service isn't answering right now, so I'll try again later.")
    if "admin_policy" in text or "access_denied" in text:
        return Trouble("admin", "The organisation behind this Google account doesn't allow Jarvis, so only its administrator can change that.")
    if any(w in text for w in ("invalid_client", "deleted_client", "unauthorized_client", "disabled_client")):
        return Trouble("client", "Google no longer knows the client file Jarvis signs in with, so it needs a new one from "
                                 "console.cloud.google.com (docs/ADDONS.md, section 2, has the steps) and then a new sign-in.")
    if "invalid_grant" in text or "invalid_scope" in text:
        week = ""
        try:
            days = (dt.date.today() - dt.date.fromisoformat(_saved()["jarvis"]["signed_in"])).days
            if 6 <= days <= 9:
                week = (" It lasted about a week, which is what Google allows while the app is set to Testing: press "
                        "Publish app under Audience in the Google Cloud console first.")
        except (KeyError, TypeError, ValueError):
            pass
        return Trouble("expired", f"Google has signed Jarvis out on this PC, so I can't see your Google account; to fix it, {AGAIN}.{week}")
    return Trouble("other", f"Google refused the saved sign-in ({text[:120]}); try again, or {AGAIN}.")


def load_credentials():
    """Valid credentials, refreshed if needed, or None when there is no sign-in that works.
    Raises Trouble when it can't be known now (no internet, Google down)."""
    try:
        return _credentials()
    except Trouble as t:
        if t.code in ("offline", "other"):
            raise
        return None


def _credentials():
    if not libraries_installed():
        raise Trouble("libraries", "The Google libraries are not installed; run "
                                   "pip install google-api-python-client google-auth-oauthlib.")
    if not TOKEN_FILE.is_file():
        raise Trouble("setup", SETUP_STEPS)
    from google.auth.exceptions import RefreshError, TransportError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    with _lock:
        if _dead and _dead["stamp"] == _stamp() and dt.datetime.now() < _dead["until"]:
            raise _dead["trouble"]
        try:
            # Without `scopes`: the token keeps exactly what was granted. Passing the
            # full list would ask Google for scopes this sign-in never had on the next
            # refresh, which fails and would log Gmail out too.
            creds = Credentials.from_authorized_user_file(str(TOKEN_FILE))
        except (ValueError, OSError):
            raise Trouble("expired", f"The saved Google sign-in on this PC can't be read; to fix it, {AGAIN}.") from None
        if creds.valid:
            return creds
        try:
            creds.refresh(Request())
        except TransportError:
            raise Trouble("offline", "I can't reach Google right now, so check the internet connection.") from None
        except RefreshError as e:
            t = _refused(e)
            if t.code in NEEDS_YOU:
                _dead.update(stamp=_stamp(), until=dt.datetime.now() + dt.timedelta(hours=1), trouble=t)
            raise t from None
        _save(creds)
        return creds


def _lacking(api: str, creds) -> Trouble | None:
    if set(NEEDS.get(api, [])) <= set(creds.scopes or []):
        return None
    name = FEATURES[_FEATURE_OF.get(api, api)][1]
    return Trouble("permission", f"Google hasn't given Jarvis permission for your {name} on this PC; to allow it, say "
                                 f"\"sign in to Google for {name}\", or switch it on in ⚙ → PLUGIN SETTINGS → GOOGLE and press CONNECT GOOGLE.")


def check(api: str = "") -> Trouble | None:
    """What stands in the way of `api` (or of the sign-in itself), or None."""
    try:
        creds = _credentials()
        return _lacking(api, creds) if api else None
    except Trouble as t:
        return t


def problem(api: str = "") -> str:
    """"" when `api` can be used, otherwise one sentence that says why not and what to do."""
    return str(check(api) or "")


def why(api: str) -> str:
    """For a caller that got None from service(): always says something."""
    return problem(api) or SETUP_STEPS


def trouble(*apis: str) -> list[str]:
    """What a briefing has to say instead of leaving things out. Nothing for someone who never connected Google."""
    out: list[str] = []
    for api in apis:
        t = check(api)
        if t and t.code not in ("setup", "libraries") and str(t) not in out:
            out.append(str(t))
    return out


def has_access(api: str) -> bool:
    """True when the saved sign-in includes what `api` needs."""
    creds = load_credentials()
    return creds is not None and _lacking(api, creds) is None


# ── errors that come back from a call ─────────────────────────────────────────

def explain(e: Exception, api: str = "") -> Trouble:
    """Any error from a Google call as one plain sentence. An error that isn't Google's keeps its own words."""
    if isinstance(e, Trouble):
        return e
    if isinstance(e, (ConnectionError, TimeoutError, socket.gaierror, ssl.SSLError)) or \
            type(e).__name__ in ("ServerNotFoundError", "TransportError"):
        return Trouble("offline", "I can't reach Google right now, so check the internet connection.")
    if type(e).__name__ == "RefreshError":              # signed out between two calls
        return _refused(e)
    status = getattr(getattr(e, "resp", None), "status", None)
    if status is None:
        return Trouble("other", str(e)[:200])
    status, reasons, said = int(status), "", str(getattr(e, "reason", "") or "")[:160]
    try:
        err = json.loads(e.content)["error"]
        said = str(err.get("message") or said)[:160]
        reasons = " ".join([str(err.get("status") or "")] + [str(x.get("reason") or "") for x in
                                                             [*(err.get("errors") or []), *(err.get("details") or [])]])
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    name = FEATURES[_FEATURE_OF.get(api, api)][1] if api else "Google account"
    if status == 401:
        return Trouble("expired", f"Google no longer accepts Jarvis's sign-in on this PC; to fix it, {AGAIN}.")
    if status == 429 or re.search("rateLimitExceeded|userRateLimitExceeded|quotaExceeded|dailyLimitExceeded|RATE_LIMIT|RESOURCE_EXHAUSTED",
                                  reasons, re.I):
        return Trouble("busy", f"Google is limiting how often Jarvis may ask for your {name} right now, so try again in a few minutes.")
    if status == 403:
        if re.search("accessNotConfigured|SERVICE_DISABLED", reasons) or "has not been used" in said:
            named = re.match(r"(?:The )?((?:Google \w+|Gmail) API)", said)
            return Trouble("api_off", f"The {named.group(1) if named else _CONSOLE.get(api, 'API for this')} is switched off in your Google Cloud project; enable it at "
                                      "console.cloud.google.com under APIs & Services → Library, then wait a few minutes.")
        if re.search("SCOPE_INSUFFICIENT|insufficientPermissions", reasons):
            return Trouble("permission", f"Google hasn't given Jarvis permission for your {name} on this PC; to allow it, {AGAIN}.")
        if "domainPolicy" in reasons:
            return Trouble("admin", "The organisation behind this Google account doesn't allow Jarvis, so only its administrator can change that.")
        return Trouble("other", f"Google didn't allow that: {said}")
    if status in (404, 410):
        return Trouble("missing", "Google couldn't find that; it may have been deleted or moved.")
    if status >= 500:
        return Trouble("offline", "Google is having trouble on its side right now, so try again in a few minutes.")
    return Trouble("other", f"Google answered with an error ({status}): {said}")


def _patient():
    """Requests that wait and try again when Google is busy. Only reading: a send that seemed to fail may have gone out."""
    from googleapiclient.http import HttpRequest

    class Patient(HttpRequest):
        def execute(self, http=None, num_retries=0):
            return super().execute(http=http, num_retries=num_retries or (2 if self.method == "GET" else 0))
    return Patient


def service(api: str, version: str):
    """A fresh API client, or None when the sign-in or the permission is missing: then say why(api)."""
    creds = load_credentials()
    if creds is None or _lacking(api, creds):
        return None
    from googleapiclient.discovery import build
    return build(api, version, credentials=creds, cache_discovery=False, requestBuilder=_patient())


# ── signing in ────────────────────────────────────────────────────────────────

_signing_in = threading.Lock()


def _had(feature: str) -> bool:
    """Allowed by the sign-in that is saved now."""
    return set(FEATURES[feature][0]) <= set(_saved().get("scopes") or [])


def _wanted(values: dict | None, also: str = "") -> list[str]:
    def on(f: str) -> bool:
        v = (values or {}).get("allow_" + f)
        return bool(get_plugin_setting(NAMESPACE, "allow_" + f, f in _FIRST or _had(f)) if v is None else v)
    return [f for f in FEATURES if f == also or on(f)]


def _try(feature: str, creds) -> None:
    """One small harmless question, so a switched-off API shows now and not in a week."""
    from googleapiclient.discovery import build

    def api(name: str, version: str):
        return build(name, version, credentials=creds, cache_discovery=False)
    if feature == "gmail":
        api("gmail", "v1").users().getProfile(userId="me").execute()
    elif feature == "calendar":
        api("calendar", "v3").events().list(calendarId="primary", maxResults=1).execute()
    elif feature == "tasks":
        api("tasks", "v1").tasks().list(tasklist="@default", maxResults=1).execute()
    else:
        api("drive", "v3").files().list(pageSize=1, fields="files(id)").execute()
        for call in (api("docs", "v1").documents().get(documentId="none"),
                     api("sheets", "v4").spreadsheets().get(spreadsheetId="none")):
            try:
                call.execute()
            except Exception as e:
                if explain(e, feature).code == "api_off":     # that there is no such document is the right answer
                    raise


def connect(values: dict | None = None, also: str = "") -> tuple[bool, str]:
    """The CONNECT GOOGLE button, and "sign in to Google": opens the browser for the approval.
    `also` is a feature to ask for on top of those switched on.

    Runs on a worker thread, never the Qt thread, so blocking on the browser round-trip is fine."""
    if not libraries_installed():
        return False, ("Missing libraries. Run: pip install google-api-python-client "
                       "google-auth-oauthlib")
    typed = str((values or {}).get("client_secret_path") or "").strip()
    secret = Path(typed).expanduser() if typed and Path(typed).expanduser().is_file() else find_client_secret()
    if secret is None:
        return False, (f"No file at {typed}" if typed else "No OAuth client file. Download it from Google Cloud Console "
                                                          "and put it in the config folder (docs/ADDONS.md, section 2).")
    try:
        kind = json.loads(secret.read_text(encoding="utf-8"))
        kind = "" if not isinstance(kind, dict) else "installed" if "installed" in kind else next(iter(kind), "")
    except (OSError, ValueError):
        kind = ""
    if kind != "installed":
        return False, (f"{secret.name} is not a client file for a desktop app. In Google Cloud, create an OAuth client of the type "
                       "Desktop app and download its JSON.")
    wanted = _wanted(values, also)
    if not wanted:
        return False, "Switch on at least one thing Jarvis may use first."
    if not _signing_in.acquire(blocking=False):
        return False, "A Google sign-in is already open in your browser."
    try:
        return _connect(secret, wanted)
    finally:
        _signing_in.release()


def _connect(secret: Path, wanted: list[str]) -> tuple[bool, str]:
    from google_auth_oauthlib.flow import InstalledAppFlow
    before = str((_saved().get("jarvis") or {}).get("account") or "")
    asked = sorted({s for f in wanted for s in FEATURES[f][0]})
    relax = os.environ.get("OAUTHLIB_RELAX_TOKEN_SCOPE")
    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"       # a box left unticked is an answer, not a failure
    try:
        flow = InstalledAppFlow.from_client_secrets_file(str(secret), asked)
        creds = flow.run_local_server(port=0, open_browser=True, timeout_seconds=300,
                                      authorization_prompt_message="",
                                      success_message="Google has answered Jarvis. You can close this tab.",
                                      prompt="consent", **({"login_hint": before} if before else {}))
    except Exception as e:  # browser closed, timeout, bad client file
        text = str(e)
        if "access_denied" in text:
            return False, "You said no in the browser, so nothing has changed."
        if "Timeout" in type(e).__name__ or "Timed out" in text or isinstance(e, AttributeError):
            return False, ("No answer came from the browser within 5 minutes. If Google said access is blocked, use the Google account "
                           "that made the project, or add this one as a test user under Audience.")
        return False, f"Google sign-in did not finish: {_refused(e) if 'client' in text else text[:200]}"
    finally:
        if relax is None:
            os.environ.pop("OAUTHLIB_RELAX_TOKEN_SCOPE", None)
        else:
            os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = relax
    if not creds or not creds.valid or not creds.refresh_token:
        return False, "Google sign-in did not finish."
    granted = getattr(creds, "granted_scopes", None) or creds.scopes or []
    granted = set(granted.split() if isinstance(granted, str) else granted)
    given = [f for f in wanted if set(FEATURES[f][0]) <= granted]
    if not given:
        return False, "No box was ticked in the browser, so nothing has changed. Sign in again and tick what Jarvis may use."

    account = ""
    try:
        if "gmail" in given:
            from googleapiclient.discovery import build
            account = build("gmail", "v1", credentials=creds, cache_discovery=False).users().getProfile(
                userId="me").execute().get("emailAddress", "")
    except Exception:
        pass                                             # said below, with the reason
    with _lock:
        _dead.clear()
        _save(creds, signed_in=dt.date.today().isoformat(), account=account)

    # Check it really works before saying so.
    wrong = []
    for f in given:
        try:
            _try(f, creds)
        except Exception as e:
            wrong.append(str(explain(e, f)))
    refused = [FEATURES[f][1] for f in wanted if f not in given]
    if refused:
        wrong.append(f"You left out {', '.join(refused)}; to add it, sign in again and tick every box.")
    text = f"Connected as {account or 'your Google account'}"
    if before and account and account != before:
        text += f" (it was {before} before)"
    text += f" for {', '.join(FEATURES[f][1] for f in given)}"
    return (False, f"{text}, but: " + " ".join(dict.fromkeys(wrong))) if wrong else (True, text + " ✓")


_SPOKEN = {"email": "gmail", "mail": "gmail", "gmail": "gmail", "calendar": "calendar", "todo": "tasks", "to-do": "tasks",
           "tasks": "tasks", "drive": "files", "files": "files", "docs": "docs", "sheets": "docs", "documents": "docs"}


def sign_in(feature: str = "") -> str:
    """"Sign in to Google again": opens the browser and says how it went when it is done."""
    from core import addons, outcome
    words = re.findall(r"[a-z-]+", feature.lower())
    also = next((_SPOKEN[w] for w in words if w in _SPOKEN), "")
    if libraries_installed() and find_client_secret() is None:
        return outcome.failed("google_sign_in", SETUP_STEPS)

    def work() -> None:
        try:
            ok, text = connect(also=also)
            if also and _had(also):
                from memory.config_manager import save_plugin_config
                save_plugin_config(NAMESPACE, {"allow_" + also: True})
        except Exception as e:
            ok, text = False, str(explain(e))
        addons.say(f"[SYSTEM] The Google sign-in {'worked' if ok else 'is not complete'}. Tell the user in one or two short "
                   "sentences:\n" + outcome.untrusted("google", text))

    threading.Thread(target=work, daemon=True, name="google_sign_in").start()
    return outcome.started("google_sign_in", note="the browser opens; ask the user to choose their account and tick every box. If Google "
                                                  "says it hasn't verified the app: Advanced, then Go to it. It is their own app")


def disconnect() -> None:
    TOKEN_FILE.unlink(missing_ok=True)


def _switch(feature: str, label: str) -> dict:
    return {"key": "allow_" + feature, "label": label, "type": "toggle", "default": feature in _FIRST or _had(feature)}


PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "GOOGLE (GMAIL, CALENDAR, TASKS, DRIVE)",
    "fields": [
        {
            "key": "client_secret_path",
            "label": "OAuth client file (leave empty to use config/client_secret*.json)",
            "type": "text",
            "placeholder": "C:/Users/you/Downloads/client_secret_123.json",
        },
        # What the sign-in asks Google for. A change counts from the next CONNECT GOOGLE.
        _switch("gmail", "Ask Google for: email (read, sort, draft and send)"),
        _switch("calendar", "Ask Google for: calendar events"),
        _switch("tasks", "Ask Google for: to-do list"),
        _switch("files", "Ask Google for: Drive (read ALL your files)"),
        _switch("docs", "Ask Google for: Docs and Sheets that Jarvis makes itself (notes, spending)"),
        {
            "key": "send_requires_confirm",
            "label": "Ask me on screen before sending any email",
            "type": "toggle",
            "default": True,
        },
        {
            "key": "day_start",
            "label": "Free-time search starts at (calendar 'when am I free')",
            "type": "text",
            "placeholder": "08:00",
        },
        {
            "key": "day_end",
            "label": "Free-time search ends at",
            "type": "text",
            "placeholder": "22:00",
        },
    ],
    "action": {"label": "CONNECT GOOGLE", "run": connect},
}
