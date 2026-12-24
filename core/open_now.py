"""
core/open_now.py — the web page or document that is open on this PC, for "send this page to my phone" and "open what I
had on my PC".

Looks only when asked, and keeps nothing. Windows are read from the front one back; Jarvis's own are passed over.

    page       the browser's address bar, read through Windows' accessibility tree: no keys pressed, nothing copied, the
               browser can stay where it is. What the page itself shows is never read, so a page can't pose as the bar.
               A private window (Incognito, InPrivate) is left alone.
    document   the file behind the window's title, found in Windows' own list of recent files. That is the last saved
               version; `unsaved` says when the title shows there are changes since.
"""
from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

BROWSERS = {"chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox", "brave.exe": "Brave", "opera.exe": "Opera",
            "vivaldi.exe": "Vivaldi", "arc.exe": "Arc", "zen.exe": "Zen"}
# In the window's name; Chrome only says it on a button and one level down. "What is incognito mode? - Chrome" is not one.
_PRIVATE = re.compile(r"\[inprivate\]|\binprivate(?: - .{0,3}microsoft.{0,3}edge)?$|\((?:incognito|inprivate|private)\)$|"
                      r"\bprivate browsing\)?$", re.I)
_PRIVATE_BUTTON = re.compile(r"(?:incognito|inprivate|private browsing)\b.{0,30}", re.I)
_HOST = re.compile(r"(?:[\w-]+\.)+[a-z][\w-]{1,}(?::\d+)?(?:[/?#]\S*)?", re.I)
_SHELL = {"explorer.exe", "searchhost.exe", "textinputhost.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe",
          "applicationframehost.exe", "lockapp.exe"}
LOOK_AT = 8                 # windows, from the front
_BUDGET = 2.5               # seconds for one browser


@dataclass
class Found:
    kind: str               # "page" or "document"
    url: str = ""
    path: str = ""
    unsaved: bool = False


class NotOpen(Exception):
    """Nothing to hand over; the message says why, in words for the user."""


def address(raw: str) -> str:
    """What stands in an address bar, as a full address: "" when it isn't one (a search being typed, a settings page)."""
    t = (raw or "").strip()
    if re.match(r"(?:https?|file)://\S+$", t, re.I):
        return t
    return "https://" + t if _HOST.fullmatch(t) else ""


def file_of(url: str) -> str:
    """The path behind file:///C:/…, or ''."""
    if not url.lower().startswith("file://"):
        return ""
    from urllib.parse import urlsplit
    from urllib.request import url2pathname
    parts = urlsplit(url)
    return (f"\\\\{parts.netloc}" if parts.netloc and parts.netloc != "localhost" else "") + url2pathname(parts.path)


def document(title: str, recent: list[str]) -> tuple[str, bool]:
    """(path, unsaved) of the recent file this window title names, or ('', False). recent: paths, newest first."""
    t = title.strip()
    unsaved = bool(re.match(r"[*●•]", t)) or bool(re.search(r"[*●•](?=\s+[-–—]\s)", t))
    t = re.sub(r"^[*●•]\s*", "", t)
    parts = [re.sub(r"\s*[*●•]$|\s*\[[^\]]*\]$|\s+\((?:read-only|protected view)\)$", "", p.strip(), flags=re.I).lower()
             for p in re.split(r"\s+[-–—|]\s+", t)]
    low = t.lower()
    for path in recent:
        name = re.split(r"[\\/]", path)[-1].lower()
        stem = name.rsplit(".", 1)[0]
        # The whole name anywhere as a word of its own, or without its ending (Office hides it) as the title's first part.
        if re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w.])", low) or (len(parts) > 1 and stem == parts[0]):
            return path, unsaved
    return "", False


# ── Windows ──────────────────────────────────────────────────────────────────

def windows() -> list[tuple[int, str, str]]:
    """(handle, title, program) of what is open, front first, without Jarvis itself."""
    if not sys.platform.startswith("win"):
        return []
    import ctypes
    from ctypes import wintypes as wt

    import psutil
    u = ctypes.WinDLL("user32")
    out: list[tuple[int, str, str]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def each(hwnd, _):
        n = u.GetWindowTextLengthW(hwnd)
        if not n or not u.IsWindowVisible(hwnd):
            return True
        pid, buf, cloaked = wt.DWORD(), ctypes.create_unicode_buffer(n + 1), ctypes.c_int(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), 14, ctypes.byref(cloaked), 4)
        if pid.value == os.getpid() or cloaked.value:
            return True
        u.GetWindowTextW(hwnd, buf, n + 1)
        try:
            exe = psutil.Process(pid.value).name().lower()
        except psutil.Error:
            return True
        if exe not in _SHELL:
            out.append((hwnd, buf.value, exe))
        return True

    u.EnumWindows(each, 0)
    return out


def bar(hwnd: int) -> tuple[str, bool]:
    """(what the address bar says, whether the window is a private one)."""
    from pywinauto.uia_element_info import UIAElementInfo

    from core import screenview
    root = UIAElementInfo(hwnd)
    if _PRIVATE.search(root.name or ""):
        return "", True
    end, queue, found = time.monotonic() + _BUDGET, [root], ""
    while queue and time.monotonic() < end:
        node = queue.pop(0)
        try:
            role = node.control_type
            if role in ("Document", "TabItem", "Menu"):       # the page: whatever it shows, it isn't the address bar
                continue
            name = node.name or ""
            if (role == "Pane" and _PRIVATE.search(name)) or (role == "Button" and _PRIVATE_BUTTON.fullmatch(name)):
                return "", True
            if not found and role in ("Edit", "ComboBox"):
                found = address(screenview._uia_value(node, "edit", name))
            queue.extend(node.children())
        except Exception:
            continue
    return found, False


def _recent() -> list[str]:
    from plugins import recent_files
    return [str(i["path"]) for i in recent_files._recent_items()]


class _Com:
    """Both ways of asking Windows need this once on every thread they run on."""

    def __enter__(self):
        import pythoncom
        pythoncom.CoInitialize()

    def __exit__(self, *_):
        import pythoncom
        pythoncom.CoUninitialize()


def look(what: str = "any") -> Found:
    """The page or document nearest the front. what: any, page, document. Raises NotOpen."""
    if not sys.platform.startswith("win"):
        raise NotOpen("only a Windows PC can tell what is open")
    with _Com():
        return choose(windows(), what, bar, _recent)


def choose(open_windows, what, bar_of, recent_of) -> Found:
    private, browser, recent = False, False, None
    for hwnd, title, exe in open_windows[:LOOK_AT]:
        if exe in BROWSERS:
            if _PRIVATE.search(title):
                private = True
                continue
            url, hidden = bar_of(hwnd)
            private, browser = private or hidden, True
            path = file_of(url)
            if path and what != "page" and Path(path).is_file():
                return Found("document", path=path)
            if url and not path and what != "document":
                return Found("page", url=url)
        elif what != "page":
            recent = recent_of() if recent is None else recent
            path, unsaved = document(title, recent)
            if path:
                return Found("document", path=path, unsaved=unsaved)
    if private:
        raise NotOpen("the browser window in front is a private one, and those are left alone")
    if what == "page":
        raise NotOpen("the browser doesn't show a web page I can read the address of" if browser else "no browser is open on the PC")
    raise NotOpen("no open document was recognised" if what == "document" else "neither a web page nor a document I recognise is open on the PC")
