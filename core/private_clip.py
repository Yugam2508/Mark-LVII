"""
core/private_clip.py — the clipboard, for text that may be a password.

read() says whether the app that copied it asked for it to be kept out of clipboard history, as password managers do.
write() asks the same: the text goes on the clipboard, but not into Windows' own history (Win+V), its cloud copy, or
Jarvis's list of what was copied (core/clip_history.py).
"""
from __future__ import annotations

import sys
import time

KEEP_OUT = "ExcludeClipboardContentFromMonitorProcessing"      # what password managers put on it, too
_NO = ("CanIncludeInClipboardHistory", "CanUploadToCloudClipboard")
_TEXT, _MOVEABLE = 13, 0x0002


def _api():
    import ctypes
    from ctypes import wintypes as wt
    u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    for f, res, args in ((u.OpenClipboard, wt.BOOL, [wt.HWND]), (u.CloseClipboard, wt.BOOL, []), (u.EmptyClipboard, wt.BOOL, []),
                         (u.GetClipboardData, wt.HANDLE, [wt.UINT]), (u.SetClipboardData, wt.HANDLE, [wt.UINT, wt.HANDLE]),
                         (u.IsClipboardFormatAvailable, wt.BOOL, [wt.UINT]), (u.RegisterClipboardFormatW, wt.UINT, [wt.LPCWSTR]),
                         (k.GlobalAlloc, wt.HGLOBAL, [wt.UINT, ctypes.c_size_t]), (k.GlobalLock, wt.LPVOID, [wt.HGLOBAL]),
                         (k.GlobalUnlock, wt.BOOL, [wt.HGLOBAL]), (k.GlobalSize, ctypes.c_size_t, [wt.HGLOBAL]),
                         (k.GlobalFree, wt.HGLOBAL, [wt.HGLOBAL])):
        f.restype, f.argtypes = res, args
    return ctypes, u, k


class _Open:
    """The clipboard belongs to one program at a time, so it can take a moment to get it."""

    def __init__(self, u, tries: int = 20):
        self.u, self.tries = u, tries

    def __enter__(self):
        for _ in range(self.tries):
            if self.u.OpenClipboard(None):
                return
            time.sleep(0.05)
        raise OSError("another program is using the clipboard")

    def __exit__(self, *_):
        self.u.CloseClipboard()


def _number(ctypes, u, k, name: str):
    h = u.GetClipboardData(u.RegisterClipboardFormatW(name))
    p = h and k.GlobalSize(h) >= 4 and k.GlobalLock(h)
    if not p:
        return None
    try:
        return ctypes.cast(p, ctypes.POINTER(ctypes.c_uint32))[0]
    finally:
        k.GlobalUnlock(h)


def kept_out() -> bool:
    """What is on the clipboard now asked to be kept out of every history. Never waits: the window's own thread asks."""
    if not sys.platform.startswith("win"):
        return False
    try:
        ctypes, u, k = _api()
        if u.IsClipboardFormatAvailable(u.RegisterClipboardFormatW(KEEP_OUT)):
            return True
        if not u.IsClipboardFormatAvailable(u.RegisterClipboardFormatW(_NO[0])):
            return False
        with _Open(u, tries=1):
            return _number(ctypes, u, k, _NO[0]) == 0
    except Exception:
        return False


def read() -> str:
    import pyperclip
    return pyperclip.paste() or ""


def write(text: str) -> None:
    if not sys.platform.startswith("win"):
        import pyperclip
        pyperclip.copy(text)
        return
    ctypes, u, k = _api()

    def put(fmt: int, raw: bytes) -> None:
        h = k.GlobalAlloc(_MOVEABLE, len(raw))
        p = h and k.GlobalLock(h)
        if not p:
            raise OSError("no memory for the clipboard")
        ctypes.memmove(p, raw, len(raw))
        k.GlobalUnlock(h)
        if not u.SetClipboardData(fmt, h):              # once set, the memory is Windows'
            k.GlobalFree(h)
            raise OSError("Windows refused the clipboard")

    with _Open(u):
        u.EmptyClipboard()
        put(u.RegisterClipboardFormatW(KEEP_OUT), b"\0\0\0\0")      # first, so the text is never there without it
        for name in _NO:
            put(u.RegisterClipboardFormatW(name), b"\0\0\0\0")
        put(_TEXT, text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\0\0")
