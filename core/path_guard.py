"""
core/path_guard.py — files Jarvis's file tools leave alone, wherever they are asked to look.

The file tools work anywhere in the home folder, and that folder also holds things no request
is ever about: SSH keys, browser cookies, Jarvis's own keys and memory, and the places Windows
runs programs from at sign-in. A web page or an email that talks the model into reading or
writing one of those would get far more than a file, so these are refused for everybody.
"""
from __future__ import annotations

from pathlib import Path

from core.code_checks import _SECRET_RE

INSTALL = Path(__file__).resolve().parent.parent
_PRIVATE_FOLDERS = frozenset({".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".mozilla", "keychains"})
_RUNS_BY_ITSELF = frozenset({"windowspowershell", "powershell", "autostart", "launchagents"})
_PROFILES = frozenset({".bashrc", ".bash_profile", ".profile", ".zshrc", ".zprofile", ".gitconfig"})


def why_not(path: Path | str, write: bool = False) -> str:
    """'' when the file tools may use this path, otherwise the reason to give."""
    try:
        p = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return "that path can't be read"
    parts = [x.lower() for x in p.parts]
    if _PRIVATE_FOLDERS & set(parts):
        return "that folder holds keys and sign-ins"
    if "appdata" in parts and "temp" not in parts:
        return "that folder holds programs' own data, browser sign-ins included"
    if p.is_relative_to(INSTALL):
        inside = p.relative_to(INSTALL).parts
        if write:
            return "that is Jarvis's own folder"
        if inside and inside[0] in ("config", "memory"):
            return "that is where Jarvis keeps its keys and memory"
    if _SECRET_RE.search(p.as_posix()) and not p.is_dir():
        return "it looks like a file of keys or passwords"
    if write and (_RUNS_BY_ITSELF & set(parts) or p.name.lower() in _PROFILES):
        return "programs there run by themselves"
    if write and INSTALL.is_relative_to(p):
        return "that folder holds Jarvis"              # moving or deleting a parent of it
    return ""
