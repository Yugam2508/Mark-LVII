"""
plugins/media_sessions.py — "what's playing?" and play/pause ONE app, not whichever has the media keys.

    "What's playing?" / "what song is this?"       action=now_playing
    "Pause Spotify" (YouTube keeps going)          action=pause  app=spotify
    "Play the YouTube video again"                 action=play   app=chrome
    "Skip this song" / "previous track in Spotify" action=next / previous
    "Pause everything"                             action=pause_all

The media keys in computer_settings go to whichever app Windows picks. This
asks Windows itself — the same list as the media flyout beside the volume
slider (Global System Media Transport Controls) — for every app that is
playing, with its title and artist, and sends play/pause/skip to the one you
name. Browsers report the tab's video (YouTube, Netflix…); Spotify, the
Media Player, VLC 4 and most music apps report their song.

No Python package is needed: Windows PowerShell 5.1, which is part of every
Windows 10/11, reaches these WinRT types directly. One call takes about a
second.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time

from core import outcome

WINDOWS = sys.platform.startswith("win")

_PS_HEAD = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $null = $task.Wait(5000); $task.Result }
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime]
$M = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]
$P = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties]
$mgr = Await ($M::RequestAsync()) $M
$cur = $mgr.GetCurrentSession()
$curId = if ($cur) { $cur.SourceAppUserModelId } else { '' }
$out = @()
$i = 0
foreach ($s in $mgr.GetSessions()) {
  $row = [ordered]@{ index = $i; app = $s.SourceAppUserModelId; title = ''; artist = ''; album = '';
    status = ''; current = ($s.SourceAppUserModelId -eq $curId); position = 0; length = 0 }
  try { $p = Await ($s.TryGetMediaPropertiesAsync()) $P; $row.title = $p.Title; $row.artist = $p.Artist; $row.album = $p.AlbumTitle } catch {}
  try { $row.status = [string]$s.GetPlaybackInfo().PlaybackStatus } catch {}
  try { $tl = $s.GetTimelineProperties(); $row.position = [int]$tl.Position.TotalSeconds; $row.length = [int]$tl.EndTime.TotalSeconds } catch {}
  $out += [pscustomobject]$row
  $i++
}
"""

_PS_LIST = _PS_HEAD + r"""
ConvertTo-Json -Compress -InputObject @($out)
"""

# {INDEXES} and {METHOD} are filled in from our own fixed tables, never from speech.
_PS_ACT = _PS_HEAD + r"""
$targets = @({INDEXES})
$ok = @()
$i = 0
foreach ($s in $mgr.GetSessions()) {
  if ($targets -contains $i) { try { $ok += [bool](Await ($s.{METHOD}()) ([bool])) } catch { $ok += $false } }
  $i++
}
ConvertTo-Json -Compress -InputObject @($ok)
"""

_METHODS = {"play": "TryPlayAsync", "pause": "TryPauseAsync", "toggle": "TryTogglePlayPauseAsync",
            "next": "TrySkipNextAsync", "previous": "TrySkipPreviousAsync", "stop": "TryStopAsync",
            "pause_all": "TryPauseAsync"}

_FRIENDLY = {"spotify": "Spotify", "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "brave": "Brave",
             "opera": "Opera", "zunemusic": "Media Player", "microsoft.media": "Media Player", "vlc": "VLC",
             "applemusic": "Apple Music", "music.ui": "Groove", "discord": "Discord"}


def friendly(app_id: str) -> str:
    """'Spotify.exe' / 'SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify' / 'Chrome' -> 'Spotify' / 'Chrome'."""
    a = (app_id or "").lower()
    for key, name in _FRIENDLY.items():
        if key in a:
            return name
    base = (app_id or "?").split("!")[-1].split("\\")[-1]
    return base[:-4] if base.lower().endswith(".exe") else base


def _ps(script: str, timeout: int = 20) -> tuple[int, str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, creationflags=flags)
    return r.returncode, (r.stdout or "").strip() or (r.stderr or "").strip()


def parse_sessions(out: str) -> list[dict]:
    try:
        data = json.loads(out or "[]")
    except ValueError:
        return []
    if isinstance(data, dict):
        data = [data]
    return [d for d in data if isinstance(d, dict)]


def pick(sessions: list[dict], app: str, action: str) -> list[dict]:
    """Which sessions an action goes to. Named app -> those; else the playing one; else Windows' current."""
    if action == "pause_all":
        return [s for s in sessions if s.get("status") == "Playing"]
    a = (app or "").lower().replace(" ", "")
    if a:
        if a in ("youtube", "netflix", "browser", "video"):
            return [s for s in sessions if friendly(s.get("app", "")) in ("Chrome", "Edge", "Firefox", "Brave", "Opera")
                    or a in str(s.get("title", "")).lower()]
        return [s for s in sessions if a in friendly(s.get("app", "")).lower().replace(" ", "")
                or a in str(s.get("app", "")).lower()]
    playing = [s for s in sessions if s.get("status") == "Playing"]
    if action == "play":
        paused = [s for s in sessions if s.get("current")] or sessions[:1]
        return paused
    return playing[:1] or [s for s in sessions if s.get("current")][:1]


def describe(s: dict) -> str:
    what = " by ".join(x for x in (s.get("title"), s.get("artist")) if x) or "something"
    pos, length = int(s.get("position") or 0), int(s.get("length") or 0)
    when = f", {pos // 60}:{pos % 60:02d} of {length // 60}:{length % 60:02d}" if length > 0 else ""
    return f"{friendly(s.get('app', ''))}: {what} ({str(s.get('status', '')).lower()}{when})"


PLUGIN = {
    "name": "media_sessions",
    "description": (
        "What is playing on this PC and play/pause/skip in ONE named app (Windows' media controls): now_playing "
        "('what's playing?', 'what song is this?') lists every app with its title, artist and whether it's playing; "
        "play / pause / toggle / next / previous / stop send to app (e.g. 'pause Spotify' while YouTube keeps "
        "playing; empty = the one playing); pause_all pauses everything. Use this rather than media keys when the "
        "user names an app or asks what's playing."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["now_playing", "play", "pause", "toggle", "next", "previous",
                                                  "stop", "pause_all"]},
            "app": {"type": "STRING", "description": "The app or site, e.g. 'Spotify', 'YouTube', 'Chrome'. Optional"},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "What's playing; play/pause/skip a named app.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "now_playing")
    app = str(parameters.get("app") or "")
    if not WINDOWS:
        return outcome.failed("media_sessions", "media sessions are read from Windows")
    try:
        code, out = _ps(_PS_LIST)
        if code != 0:
            return outcome.failed("media_sessions", f"Windows wouldn't list media: {out[:140]}")
        sessions = parse_sessions(out)
        if action == "now_playing":
            if not sessions:
                return outcome.done("now_playing", playing="nothing")
            shown = [describe(s) for s in sorted(sessions, key=lambda s: s.get("status") != "Playing")]
            if player:
                try:
                    player.write_log("NOW PLAYING: " + " | ".join(shown))
                except Exception:
                    pass
            return outcome.done("now_playing") + "\n" + outcome.untrusted("media", "\n".join(shown))

        method = _METHODS.get(action)
        if not method:
            return outcome.failed("media_sessions", f"unknown action {action}")
        targets = pick(sessions, app, action)
        if not targets:
            return outcome.failed(f"media_{action}", f"nothing {'from ' + app if app else ''} is in Windows' media "
                                  "controls right now".replace("  ", " "))
        idx = ",".join(str(int(s["index"])) for s in targets)
        code, out = _ps(_PS_ACT.replace("{INDEXES}", idx).replace("{METHOD}", method))
        names = ", ".join(sorted({friendly(s.get("app", "")) for s in targets}))
        try:
            accepted = json.loads(out) if code == 0 else []
        except ValueError:
            accepted = []
        accepted = accepted if isinstance(accepted, list) else [accepted]
        if not accepted or not all(bool(a) for a in accepted):
            return outcome.failed(f"media_{action}", f"{names} refused or didn't answer ({out[:100]})")
        want = {"play": "Playing", "pause": "Paused", "pause_all": "Paused", "stop": "Stopped"}.get(action)
        if not want:
            return outcome.unverified(f"media_{action}", "the app accepted it; its new state isn't re-read",
                                      app=names)
        time.sleep(0.6)
        code, out = _ps(_PS_LIST)
        after = {s.get("app"): s.get("status") for s in parse_sessions(out)} if code == 0 else {}
        if all(after.get(s.get("app")) in (want, "Stopped", "Closed", None) if want != "Playing"
               else after.get(s.get("app")) == want for s in targets):
            return outcome.done(f"media_{action}", app=names)
        return outcome.unverified(f"media_{action}", "the app accepted it but still reports its old state",
                                  app=names)
    except subprocess.TimeoutExpired:
        return outcome.failed("media_sessions", "Windows took too long to answer")
    except Exception as e:
        return outcome.failed("media_sessions", str(e)[:160])
