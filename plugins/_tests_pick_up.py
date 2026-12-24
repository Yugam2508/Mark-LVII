"""
Self-tests for picking up on one device what is open or copied on the other, with the stand-in phone of
_tests_phone_files on the real server. No window, browser or clipboard of this computer is touched.

    python -m plugins._tests_pick_up
"""
from __future__ import annotations

import asyncio
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from plugins._tests_phone_files import Phone, _with_server  # first: it stands in for a missing sound system

from core import addons, clip_history, offline_brain, open_now, private_clip
from core.open_now import Found, NotOpen
from plugins import pick_up

SECRET = "hunter2 correct horse"
ALL = ("receive_file", "pick_up", "photo_files")
YES = {"ok": True, "text": "ok"}


def _asked(p: Phone) -> list[dict]:
    return [a for name, a in p.answers.get("asked", []) if name == "pick_up"]


async def _run(action: str, what: str = "any") -> str:
    return await asyncio.to_thread(pick_up.run, {"action": action, "what": what})


def test_addresses():
    a = open_now.address
    assert a("example.com/a?b=1") == "https://example.com/a?b=1" and a(" http://nas:8080/x ") == "http://nas:8080/x"
    for no in ("", "best pasta recipe", "chrome://settings", "javascript:alert(1)", "about:blank", "3.14", "localhost"):
        assert a(no) == "", no
    assert open_now.file_of("https://x.com/a") == ""
    assert open_now.file_of("file:///tmp/my%20notes.pdf").replace("\\", "/").endswith("/tmp/my notes.pdf")


def test_titles_name_the_file():
    recent = [r"C:\w\Thesis draft.docx", r"C:\w\main.py", r"C:\w\budget.xlsx", r"C:\w\a.txt"]
    d = open_now.document
    assert d("Thesis draft - Word", recent) == (recent[0], False)
    assert d("Thesis draft.docx  [Compatibility Mode] - Word", recent) == (recent[0], False)
    assert d("● main.py - jarvis - Visual Studio Code", recent) == (recent[1], True)
    assert d("*budget.xlsx - LibreOffice Calc", recent) == (recent[2], True)
    for no in ("Budget talk - Slack", "domain.py - Code", "main.pyc - Code", "Spotify", "a - Notepad++ x", ""):
        assert d(no, recent)[0] in ("", recent[3] if no.startswith("a -") else ""), no


def test_front_window_wins():
    wins = [(1, "Spotify", "spotify.exe"), (2, "Thesis - Word", "winword.exe"), (3, "News - Chrome", "chrome.exe")]
    pick = lambda what, w=wins, bar=("https://news.example/x", False): open_now.choose(w, what, lambda h: bar, lambda: ["/w/Thesis.docx"])
    assert pick("any") == Found("document", path="/w/Thesis.docx")
    assert pick("page") == Found("page", url="https://news.example/x")
    private = [(1, "New tab - Microsoft Edge InPrivate", "msedge.exe")]
    for w, bar, why in ((private, ("https://x.com", False), "private"), (wins[2:], ("", True), "private"), (wins[2:], ("", False), "address"), ([], ("", False), "no browser")):
        try:
            raise AssertionError(pick("page", w, bar))
        except NotOpen as e:
            assert why in str(e), e
    for t, yes in (("Example - [InPrivate] - Microsoft\u200b Edge", True), ("Example — Mozilla Firefox Private Browsing", True),
                   ("Example - Google Chrome (Incognito)", True), ("What is incognito mode? - Google Chrome", False),
                   ("Private browsing explained — Mozilla Firefox", False)):
        assert bool(open_now._PRIVATE.search(t)) is yes, t
    try:
        raise AssertionError(pick("document", wins[2:]))
    except NotOpen:
        pass


def test_page_and_document_to_the_phone():
    async def body(_d, port, root, _a):
        async with Phone(port, ALL) as p:
            p.answers["pick_up"] = {**YES, "data": {"opened": True}}
            with mock.patch.object(open_now, "look", lambda w: Found("page", url="https://news.example/x?token=abc")):
                said = await _run("to_phone")
            assert said.startswith("status=done") and "open on the phone" in said and "token" not in said, said
            assert _asked(p)[-1] == {"op": "link", "url": "https://news.example/x?token=abc"}
            assert offline_brain.spoken(said) == "It is open on the phone."
            f = root / "Thesis.docx"
            f.write_bytes(b"words")
            with mock.patch.object(open_now, "look", lambda w: Found("document", path=str(f), unsaved=True)):
                said = await _run("to_phone", "document")
            assert p.saved == {"Thesis.docx": b"words"} and "last saved" in said, said
            hidden = root / "secret.docx"
            hidden.write_bytes(b"x")
            with mock.patch.object(open_now, "look", lambda w: Found("document", path=str(hidden))):
                said = await _run("to_phone")
            assert said.startswith("status=failed") and "private" in said and len(p.saved) == 1, said
    _with_server(body)


def test_copied_text_is_seen_by_nobody():
    """Not by the model, the log, the clipboard history or the transcript; in both directions."""
    out, here = io.StringIO(), []

    async def body(_d, port, _root, a):
        cards = []
        with mock.patch.object(private_clip, "read", lambda: SECRET), mock.patch.object(private_clip, "write", here.append), \
                mock.patch.object(addons, "notice", lambda *x, **_k: cards.append(x)), \
                mock.patch("core.transcript.append", lambda *x: cards.append(x)):
            async with Phone(port, ALL) as p:
                p.answers["pick_up"] = YES
                said = [await _run("to_phone", "copied")]
                assert _asked(p)[-1] == {"op": "text", "text": SECRET}
                p.answers["pick_up"] = {**YES, "data": {"text": SECRET}}
                said.append(await _run("from_phone", "copied"))
                assert here == [SECRET]
                p.answers["pick_up"] = {**YES, "data": {"waiting": True}}
                said.append(await _run("from_phone", "copied"))
                assert said[-1].startswith("status=started") and "tap" in offline_brain.spoken(said[-1])
                await p.ws.send(json.dumps({"type": "pick_up_text", "text": SECRET}))
                await p.until(lambda: len(here) == 2 and cards)
                await p.ws.send(json.dumps({"type": "pick_up_text", "text": "not asked for"}))
                await p.until(lambda: _asked(p)[-1].get("op") == "say")
                assert len(here) == 2, "only what this PC asked for"
                shown = str(said) + str(cards) + str(a.notes) + str(a._session_log) + str(clip_history.recent(40) if hasattr(clip_history, "recent") else "")
                assert "hunter2" not in shown and str(len(SECRET)) in said[0], shown
    with redirect_stdout(out):
        _with_server(body)
    assert "hunter2" not in out.getvalue(), out.getvalue()


def test_an_error_does_not_show_it_either():
    with mock.patch.object(private_clip, "read", lambda: SECRET), \
            mock.patch("plugins.phone_control.phone", side_effect=ValueError(f"bad {SECRET}")):
        said = pick_up.run({"action": "to_phone", "what": "copied"})
    assert said.startswith("status=failed") and "hunter2" not in said, said


def test_page_from_the_phone():
    opened = []

    async def body(_d, port, _root, _a):
        async with Phone(port, ALL) as p:
            for url, ok in (("https://example.com/a", True), ("file:///C:/Windows/x.exe", False), ("calc:", False), ("", False)):
                p.answers["pick_up"] = {**YES, "data": {"url": url}}
                said = await _run("from_phone")
                assert said.startswith("status=failed") != ok, (url, said)
            p.answers["pick_up"] = {"ok": False, "text": "This phone doesn't know how to pick_up yet"}
            assert "update" in await _run("from_phone")
    with mock.patch.object(pick_up.webbrowser, "open", opened.append):
        _with_server(body)
    assert opened == ["https://example.com/a"]


def test_photo_opens_when_it_is_here():
    opened = []

    async def body(_d, port, _root, _a):
        async with Phone(port, ALL) as p:
            p.answers["photo_files"] = YES
            job = asyncio.create_task(_run("from_phone", "photo"))
            await p.until(lambda: p.answers.get("asked"))
            await asyncio.to_thread(p.upload, "IMG_1.jpg", b"\xff\xd8photo", "0000000000001-0000-0001")
            said = await job
            assert not said.startswith("status=failed") and len(opened) == 1 and Path(opened[0]).suffix == ".jpg", (said, opened)
    with mock.patch("plugins.phone_files._open", lambda path: opened.append(path) or "status=unverified action=phone_file_open"):
        _with_server(body)


def test_asked_on_the_phone():
    async def body(_d, port, _root, _a):
        async with Phone(port, ALL) as p:
            p.answers["pick_up"] = YES
            with mock.patch.object(open_now, "look", lambda w: Found("page", url="https://a.example/" + w)):
                await p.ws.send(json.dumps({"type": "pick_up", "way": "from_pc", "what": "page"}))
                await p.until(lambda: _asked(p))
            assert _asked(p) == [{"op": "link", "url": "https://a.example/page"}]
            with mock.patch.object(open_now, "look", side_effect=NotOpen("no browser is open on the PC")):
                await p.ws.send(json.dumps({"type": "pick_up", "way": "from_pc", "what": "rm -rf"}))
                await p.until(lambda: len(_asked(p)) == 2)
            assert _asked(p)[-1] == {"op": "say", "text": "No browser is open on the PC"}
    _with_server(body)


def test_nothing_without_a_phone():
    with mock.patch.object(private_clip, "read", lambda: ""):
        assert "no text is copied" in pick_up.run({"action": "to_phone", "what": "copied"})
    assert pick_up.run({"action": "to_phone", "what": "photo"}).startswith("status=failed")
    assert pick_up.run({}).startswith("status=failed")


def test_private_clipboard_on_windows():
    if not sys.platform.startswith("win"):
        return
    import pyperclip
    before = private_clip.read()
    try:
        private_clip.write("a\nü😀")
        assert private_clip.read().replace("\r\n", "\n") == "a\nü😀" and private_clip.kept_out()
        pyperclip.copy("plain")
        assert private_clip.read() == "plain" and not private_clip.kept_out()
        assert isinstance(open_now.windows(), list)
    finally:
        pyperclip.copy(before)


def _main() -> int:
    failed = 0
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_")]
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception as e:
            failed += 1
            import traceback
            traceback.print_exc()
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
    print(f"{len(tests) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
