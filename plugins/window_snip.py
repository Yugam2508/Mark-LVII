"""
plugins/window_snip.py — "screenshot VS Code", "copy the text out of this window".

    "Screenshot this window" / "snip Chrome"          action=window   name=chrome
    "Screenshot the whole screen"                     action=screen
    "Copy the text from the PDF window"               action=copy_text name=pdf

A window is captured with Windows' PrintWindow, so JARVIS's own window or
anything else lying on top of it does not end up in the picture, and it isn't
brought to the front. The picture is saved in Pictures\\JARVIS and put on the
clipboard, ready to paste into Discord, WhatsApp or an email.

copy_text puts the window's readable text on the clipboard (the same reading as
window_reader — text the app shows, not a picture of it), which is handy for an
error dialog, a PDF that won't let you select, or a settings page.
"""
from __future__ import annotations

import io
import re
import sys
import time
from pathlib import Path

from core import outcome

WINDOWS = sys.platform.startswith("win")


def _out_dir() -> Path:
    d = Path.home() / "Pictures" / "JARVIS"
    d.mkdir(parents=True, exist_ok=True)
    return d


def file_name(app: str, now: float | None = None) -> str:
    stamp = time.strftime("%Y-%m-%d %H.%M.%S", time.localtime(now or time.time()))
    safe = re.sub(r"[^\w\-]+", "-", (app or "screen").lower()).strip("-")[:30] or "screen"
    return f"{stamp} {safe}.png"


def _print_window(hwnd: int):
    """The window's own pixels as a PIL image, even when covered."""
    import ctypes
    from ctypes import wintypes as wt
    from PIL import Image
    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    u.GetWindowDC.argtypes = [wt.HWND]
    u.GetWindowDC.restype = wt.HDC
    u.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
    u.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    g.CreateCompatibleDC.argtypes = [wt.HDC]
    g.CreateCompatibleDC.restype = wt.HDC
    g.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
    g.CreateCompatibleBitmap.restype = wt.HBITMAP
    g.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
    g.SelectObject.restype = wt.HGDIOBJ
    g.DeleteObject.argtypes = [wt.HGDIOBJ]
    g.DeleteDC.argtypes = [wt.HDC]
    g.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]

    if u.IsIconic(hwnd):
        raise RuntimeError("that window is minimised; restore it first")
    r = wt.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    if w <= 0 or h <= 0:
        raise RuntimeError("that window has no size")
    wdc = u.GetWindowDC(hwnd)
    mdc = g.CreateCompatibleDC(wdc)
    bmp = g.CreateCompatibleBitmap(wdc, w, h)
    old = g.SelectObject(mdc, bmp)
    try:
        if not u.PrintWindow(hwnd, mdc, 2):                  # PW_RENDERFULLCONTENT: GPU-drawn apps too
            raise RuntimeError("Windows wouldn't capture that window")

        class BIH(ctypes.Structure):
            _fields_ = [("biSize", wt.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                        ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]
        bih = BIH(ctypes.sizeof(BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)   # negative height: top-down rows
        buf = ctypes.create_string_buffer(w * h * 4)
        g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bih), 0)
        return Image.frombuffer("RGB", (w, h), buf.raw, "raw", "BGRX", 0, 1)
    finally:
        g.SelectObject(mdc, old)
        g.DeleteObject(bmp)
        g.DeleteDC(mdc)
        u.ReleaseDC(hwnd, wdc)


def _screen_image():
    from PIL import Image
    from core import screenview
    with screenview._mss() as sct:
        shot = sct.grab(sct.monitors[0])                       # every monitor together
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def dib_bytes(img) -> bytes:
    """A PIL image as clipboard CF_DIB data (a BMP file without its 14-byte header)."""
    out = io.BytesIO()
    img.convert("RGB").save(out, "BMP")
    return out.getvalue()[14:]


def _to_clipboard_image(img) -> bool:
    try:
        import win32clipboard
        data = dib_bytes(img)
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32clipboard.CF_DIB, data)
        finally:
            win32clipboard.CloseClipboard()
        return True
    except Exception:
        return False


def _target(name: str):
    from plugins import window_reader as wr
    from plugins.windows_control import win
    return wr.pick_window(name, win().list(), lambda h: wr._own_pid(wr._pid_of(h)),
                          lambda h: wr._process_name(wr._pid_of(h)))


PLUGIN = {
    "name": "window_snip",
    "description": (
        "Screenshots on this PC: window (one app's window, even if something covers it; name = app or title "
        "words, empty = the window the user was last in), screen (all monitors). The picture is saved in "
        "Pictures\\JARVIS and copied to the clipboard to paste anywhere. copy_text puts a window's readable text "
        "on the clipboard."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["window", "screen", "copy_text"]},
            "name": {"type": "STRING", "description": "App or window title words; empty = last window"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Screenshot a window or the screen to the clipboard; copy a window's text.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "window")
    if not WINDOWS:
        return outcome.failed("window_snip", "window capture is built for Windows")
    try:
        if action == "screen":
            img, app, title = _screen_image(), "screen", "all screens"
        else:
            hit = _target(str(parameters.get("name") or ""))
            if not hit:
                return outcome.failed("window_snip", f"no open window matches {parameters.get('name') or 'that'}")
            hwnd, title = hit
            from plugins import window_reader as wr
            app = re.sub(r"(?i)\.exe$", "", wr._process_name(wr._pid_of(hwnd))) or "window"
            if action == "copy_text":
                text, _src = wr._read_window(hwnd)
                if not text.strip():
                    return outcome.failed("window_copy_text", "that window exposes no readable text", app=app)
                import pyperclip
                pyperclip.copy(text)
                return outcome.done("window_copy_text", app=app, chars=len(text),
                                    lines=text.count("\n") + 1)
            img = _print_window(hwnd)
        path = _out_dir() / file_name(app)
        img.save(path)
        on_clip = _to_clipboard_image(img)
        if player:
            try:
                player.write_log(f"Screenshot saved: {path}")
            except Exception:
                pass
        return outcome.done(f"snip_{action}", saved=str(path), size=f"{img.width}x{img.height}",
                            on_clipboard=on_clip, window=title[:60])
    except Exception as e:
        return outcome.failed(f"snip_{action}", str(e)[:160])
