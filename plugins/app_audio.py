"""
plugins/app_audio.py — the volume mixer, by voice: one app at a time.

    "What's making sound?"                         action=list
    "Turn Discord down to 30"                      action=set    app=discord level=30
    "Spotify a bit louder"                         action=up     app=spotify (default +15)
    "Mute Chrome" / "unmute Chrome"                action=mute / unmute
    "Only play Spotify" / "mute everything else"   action=solo   app=spotify
    "Bring all the sound back"                     action=unsolo

computer_settings owns the MASTER volume. This is the per-app mixer (Windows'
"Volume mixer"), through pycaw's audio sessions. Every change pushes an undo,
so "undo" puts the level back. `solo` remembers what it muted, and `unsolo`
unmutes only those apps, never one you had muted yourself.
"""
from __future__ import annotations

import sys
import threading

from core import outcome

WINDOWS = sys.platform.startswith("win")
_soloed: list[str] = []            # process names solo muted, for unsolo
_lock = threading.Lock()


def _norm(name: str) -> str:
    n = (name or "").lower().strip()
    return n[:-4] if n.endswith(".exe") else n


def matches(spoken: str, proc: str) -> bool:
    """'spotify' -> Spotify.exe, 'vs code' -> Code.exe, 'edge' -> msedge.exe, 'chrome' -> chrome.exe."""
    s, p = _norm(spoken).replace(" ", ""), _norm(proc)
    aliases = {"vscode": "code", "edge": "msedge", "teams": "ms-teams", "whatsapp": "whatsapp",
               "youtube": "chrome", "browser": "chrome"}
    s = aliases.get(s, s)
    return bool(s) and (s == p or s in p or (len(p) > 3 and p in s))


def _sessions() -> list:
    """[(process_name, session)] for every audio session that belongs to a process."""
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass
    from pycaw.pycaw import AudioUtilities
    out = []
    for s in AudioUtilities.GetAllSessions():
        try:
            if s.Process is not None:
                out.append((s.Process.name(), s))
        except Exception:
            continue
    return out


def _vol(s):
    return s.SimpleAudioVolume


def _level(s) -> int:
    return round(_vol(s).GetMasterVolume() * 100)


def _set_level(s, pct: int) -> None:
    _vol(s).SetMasterVolume(max(0, min(100, pct)) / 100.0, None)


def _muted(s) -> bool:
    return bool(_vol(s).GetMute())


def _set_mute(s, on: bool) -> None:
    _vol(s).SetMute(1 if on else 0, None)


def _push_undo(label: str, fn) -> None:
    try:
        from core import undo
        undo.push_undo(label, fn)
    except Exception:
        pass


PLUGIN = {
    "name": "app_audio",
    "description": (
        "Per-app volume on this PC (the Windows volume mixer): list which apps are playing sound and at what level; "
        "set / up / down one app's volume ('turn Discord down to 30', 'Spotify louder'); mute / unmute one app; "
        "solo (mute every other app, 'only play Spotify'); unsolo (unmute what solo muted). For the overall "
        "volume use computer_settings. app = the app as the user said it."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["list", "set", "up", "down", "mute", "unmute", "solo", "unsolo"]},
            "app": {"type": "STRING", "description": "The app, e.g. 'Spotify', 'Discord', 'Chrome'"},
            "level": {"type": "INTEGER", "description": "For set: 0-100. For up/down: how much (default 15)"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Per-app volume: list, set, up/down, mute, solo one app.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "list")
    app = str(parameters.get("app") or "").strip()
    if not WINDOWS:
        return outcome.failed("app_audio", "the per-app mixer is built for Windows")
    try:
        sessions = _sessions()
        if action == "list":
            rows = {}
            for name, s in sessions:
                try:
                    playing = s.State == 1
                    rows.setdefault(_norm(name), (playing, _level(s), _muted(s)))
                except Exception:
                    continue
            if not rows:
                return outcome.done("app_audio_list", apps="none")
            text = "; ".join(f"{n}: {lvl}%{' muted' if m else ''}{' (playing)' if p else ''}"
                             for n, (p, lvl, m) in sorted(rows.items(), key=lambda r: not r[1][0]))
            return outcome.done("app_audio_list", apps=text)

        if action == "unsolo":
            with _lock:
                names = list(_soloed)
                _soloed.clear()
            for name, s in sessions:
                if _norm(name) in names:
                    _set_mute(s, False)
            return outcome.done("app_audio_unsolo", unmuted=", ".join(names) or "nothing")

        if not app:
            return outcome.ask("app_audio", "Which app?")
        mine = [(n, s) for n, s in sessions if matches(app, n)]
        if action == "solo":
            if not mine:
                return outcome.failed("app_audio_solo", f"{app} isn't playing or open with sound")
            muted = []
            for n, s in sessions:
                if not matches(app, n) and not _muted(s):
                    _set_mute(s, True)
                    muted.append(_norm(n))
            for _, s in mine:
                _set_mute(s, False)
            with _lock:
                _soloed[:] = sorted(set(_soloed) | set(muted))
            return outcome.done("app_audio_solo", app=app, muted=", ".join(sorted(set(muted))) or "nothing else")

        if not mine:
            return outcome.failed(f"app_audio_{action}", f"no app called {app} has sound open; say 'what's making "
                                  "sound' to list them")
        before = [(s, _level(s), _muted(s)) for _, s in mine]

        def restore() -> str:
            for s, lvl, m in before:
                _set_level(s, lvl)
                _set_mute(s, m)
            return f"{app} is back to {before[0][1]}%"

        if action in ("mute", "unmute"):
            for _, s in mine:
                _set_mute(s, action == "mute")
        else:
            cur = before[0][1]
            amount = int(parameters.get("level") or (15 if action != "set" else cur))
            target = amount if action == "set" else cur + amount if action == "up" else cur - amount
            for _, s in mine:
                _set_level(s, target)
                if target > 0:
                    _set_mute(s, False)
        _push_undo(f"{app} volume", restore)
        after = _level(mine[0][1])
        return outcome.done(f"app_audio_{action}", app=_norm(mine[0][0]), level=f"{after}%",
                            muted=_muted(mine[0][1]) or None)
    except ImportError:
        return outcome.failed("app_audio", "pycaw is not installed (pip install pycaw)")
    except Exception as e:
        return outcome.failed(f"app_audio_{action}", str(e)[:160])
