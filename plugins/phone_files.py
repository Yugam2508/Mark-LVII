"""
plugins/phone_files.py — files between this PC and your phone.

    "Send that PDF to my phone" / "send thesis.pdf to my phone"    action=send
    "Send my latest download / last screenshot to my phone"        action=send  which=download / screenshot
    "What did I send from my phone?" / "open it"                   action=received / open
    "Get my last three photos off my phone"                        action=get_photos  count=3
    "Open the folder that sends to my phone"                       action=folder

On the phone: Share, then Jarvis, in any app sends files here (also several at once). See core/phone_files.py.
"""
from __future__ import annotations

import os
from pathlib import Path

from core import outcome, phone_files

PLUGIN = {
    "name": "phone_files",
    "description": (
        "Move files between this PC and the user's phone. send = a file or folder from this PC to the phone's "
        "Downloads: path (full path), or name (words from its name), or which = download / screenshot / received "
        "for the newest one, or none of them for the file loaded in Jarvis. If the phone is away it goes when it is "
        "back. received = what the phone sent here; open = open the newest one it sent (or name). get_photos = the "
        "phone's latest photos in full quality (count, kind = camera / screenshots). waiting = what is still waiting "
        "for the phone; folder = open the folder whose files go to the phone by themselves. For text or a link use "
        "phone_control send_to_phone."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["send", "received", "open", "get_photos", "waiting", "folder"]},
            "path": {"type": "STRING", "description": "For send: the file's or folder's full path"},
            "name": {"type": "STRING", "description": "For send / open: words from the file's name"},
            "which": {"type": "STRING", "enum": ["download", "screenshot", "received"],
                      "description": "For send: the newest one of these"},
            "count": {"type": "INTEGER", "description": "For get_photos: how many, 1-20"},
            "kind": {"type": "STRING", "enum": ["any", "camera", "screenshots"], "description": "For get_photos"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Send files to the phone, open what the phone sent, fetch its photos.",
}

_PARTIAL = (".crdownload", ".part", ".tmp", ".download")


def _newest(folder: Path) -> Path | None:
    try:
        files = [p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")
                 and p.suffix.lower() not in _PARTIAL and p.name.lower() != "desktop.ini"]
        return max(files, key=lambda p: p.stat().st_mtime, default=None)
    except OSError:
        return None


def _screenshots() -> Path | None:
    home = Path.home()
    found = [_newest(d) for d in (home / "Pictures" / "Screenshots", home / "OneDrive" / "Pictures" / "Screenshots")]
    return max((p for p in found if p), key=lambda p: p.stat().st_mtime, default=None)


def choose(p: dict, player=None) -> tuple[Path | None, str]:
    """(the file meant, '') or (None, what to say)."""
    path, name, which = (str(p.get(k) or "").strip() for k in ("path", "name", "which"))
    if path:
        return Path(path).expanduser(), ""
    if name:
        from plugins import file_finder
        file_finder._ensure_index(6.0)
        hits = [h for h in file_finder.search(name, limit=8) if os.path.exists(h["path"])]
        exact = [h for h in hits if name.lower() in (h["name"].lower(), Path(h["name"]).stem.lower())]
        hits = exact or hits
        if not hits:
            return None, outcome.failed("phone_send_file", f"I found no file called {name}")
        if len(hits) > 1:
            listing = "\n".join(h["path"] for h in hits[:6])
            return None, outcome.ask("phone_send_file", "Which one? Then call again with its path.") + "\n" + \
                outcome.untrusted("files", listing)
        return Path(hits[0]["path"]), ""
    if which == "received":
        got = phone_files.arrived(1)
        return (Path(got[0]["path"]), "") if got else (None, outcome.failed("phone_send_file", "the phone sent nothing yet"))
    if which:
        f = _screenshots() if which == "screenshot" else _newest(Path.home() / "Downloads")
        return (f, "") if f else (None, outcome.failed("phone_send_file", f"there is no {which} to send"))
    loaded = getattr(player, "current_file", None)
    if isinstance(loaded, str) and loaded:
        return Path(loaded), ""
    return None, outcome.ask("phone_send_file", "Which file?")


def _open(path: str) -> str:
    # Opening a program or a script runs it, and this one came from another device.
    from core import confirm
    from plugins.phone_vitals import _open as show
    name = Path(path).name
    if Path(path).suffix.lower() in RUNS:
        return confirm.request(f"open_from_phone:{name[:40]}", f"Run {name[:60]}",
                               f"{name} came from your phone and is a program or script. Run it?",
                               lambda: (show(Path(path)), outcome.done("phone_file_open"))[1])
    show(Path(path))
    return outcome.unverified("phone_file_open", "the PC was asked to open it") + "\n" + outcome.untrusted("filename", name)


RUNS = {".exe", ".msi", ".msix", ".appx", ".bat", ".cmd", ".com", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh",
        ".hta", ".scr", ".pif", ".lnk", ".url", ".reg", ".jar", ".py", ".pyw", ".cpl", ".msc", ".inf", ".chm", ".sh",
        ".desktop", ".application", ".appinstaller", ".settingcontent-ms", ".iso", ".img", ".vhd", ".vhdx", ".library-ms"}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "send")
    try:
        if action == "send":
            f, say = choose(parameters, player)
            if f is None:
                return say
            try:
                how, _detail = phone_files.send(f)
            except ValueError as e:
                return outcome.failed("phone_send_file", str(e))
            named = "\n" + outcome.untrusted("filename", f.name)
            if how == "sent":
                return outcome.done("phone_send_file", where="the phone's Downloads") + named
            if how == "coming":
                return outcome.started("phone_send_file", note="the phone is downloading it and shows it when done") + named
            return outcome.started("phone_send_file", note="NOT sent yet: the phone isn't linked. It goes by itself "
                                   "when the phone is back") + named
        if action in ("received", "open"):
            rows, want = phone_files.arrived(), str(parameters.get("name") or "").lower().strip()
            rows = [r for r in rows if all(w in r["name"].lower() for w in want.split())]
            if not rows:
                return outcome.failed(f"phone_files_{action}", "nothing like that came from the phone since Jarvis started")
            if action == "open":
                return _open(rows[0]["path"])
            return outcome.done("phone_files_received", count=len(rows)) + "\n" + outcome.untrusted(
                "files", "\n".join(f"{r['path']} ({phone_files.size_text(r['size'])})" for r in rows))
        if action == "get_photos":
            from plugins.phone_control import phone
            count = max(1, min(20, int(parameters.get("count") or 1)))
            kind = str(parameters.get("kind") or "")
            r = phone("photo_files", {"kind": "" if kind == "any" else kind, "count": count})
            return outcome.started("phone_get_photos", note="they arrive one by one with a card each",
                                   result=r.get("text", "")) if r.get("ok") else \
                outcome.failed("phone_get_photos", r.get("text") or "no answer")
        if action == "waiting":
            names = phone_files.waiting()
            return outcome.done("phone_files_waiting", count=len(names)) + (
                "\n" + outcome.untrusted("files", "\n".join(names)) if names else "")
        if action == "folder":
            from plugins.phone_vitals import _open as show
            d = phone_files.folder()
            d.mkdir(parents=True, exist_ok=True)
            show(d)
            return outcome.done("phone_files_folder", folder=str(d), note="anything put in it goes to the phone")
        return outcome.failed("phone_files", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"phone_files_{action}", str(e)[:160])
