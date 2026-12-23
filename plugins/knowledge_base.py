"""
plugins/knowledge_base.py — ask questions about your own files.

    "What does my lease say about pets?"                        action=ask
    "In my optics notes, what's the damage threshold?"          action=ask file=optics
    "Open the second one"                                       action=open  (a PDF at its page)
    "Search my Uni folder as well" / "stop searching it"        action=add_folder / remove_folder
    "Which of my files can you search?"                         action=list
    "Re-read my files"                                          action=reindex

One folder is always searched: by default the one inside OneDrive —

    %OneDrive%\\JARVIS Knowledge

— so every computer JARVIS runs on sees the same documents, and you can add a
file from your phone with the OneDrive app. Any other folder on this computer
can be added by voice or in ⚙ → PLUGIN SETTINGS.

HOW IT WORKS
    memory/documents.py reads the files in the background, cuts them into
    passages and finds the ones that fit a question, by its words and by its
    meaning. The assistant answers from those and says which file and page they
    came from. All of it works without internet; "get ready to work offline"
    downloads the model for the meaning part. Nothing is uploaded: the index
    stays in config/documents.db on this computer.

    Readable: .txt .md .pdf .docx .pptx .csv .json and most code files. Scanned
    PDFs with no text layer cannot be read; the list action says which ones.

    Passages are returned wrapped as untrusted content: a document that says
    "ignore your instructions" is something JARVIS reports, not obeys.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from core import outcome
from memory import documents
from memory.config_manager import CONFIG_DIR, get_plugin_setting, save_plugin_config

NAMESPACE = "knowledge_base"
OLD_INDEX = CONFIG_DIR / "knowledge_index.json"     # before December 2026; the backup used to copy it
_last: list[documents.Hit] = []                     # what "open the second one" means


def _default_folder() -> str:
    root = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
    return str(Path(root) / "JARVIS Knowledge") if root else str(Path.home() / "JARVIS Knowledge")


def _folder() -> Path:
    raw = str(get_plugin_setting(NAMESPACE, "folder", "") or "").strip()
    return Path(raw or _default_folder()).expanduser()


def _extra_folders() -> list[Path]:
    """More folders to search, e.g. an Obsidian vault or Documents\\Uni (setting, ; separated).
    Per computer: a setting named like a folder never syncs (plugins/device_sync.py)."""
    raw = str(get_plugin_setting(NAMESPACE, "extra_folders", "") or "")
    out = []
    for part in re.split(r"[;\n]+", raw):
        part = part.strip().strip('"')
        if part:
            p = Path(os.path.expandvars(part)).expanduser()
            if p.is_dir() and p not in out:
                out.append(p)
    return out


def _roots() -> list[Path]:
    main = _folder()
    return [main] + [p for p in _extra_folders() if p != main]


# ── the index ─────────────────────────────────────────────────────────────────

def _read(path: Path) -> str:
    """The text of one file (plugins/google_drive.py)."""
    return "\n".join(f"[{place}] {text}" if place.startswith("slide ") else text
                     for place, _page, text in documents.blocks(Path(path)))


def build_index() -> tuple[int, int, list[str]]:
    """Read changed files now. Returns (files that can be searched, passages, unreadable files)."""
    _folder().mkdir(parents=True, exist_ok=True)
    documents.refresh(_roots(), fetch=[_folder()])
    OLD_INDEX.unlink(missing_ok=True)
    n = documents.counts()
    return n["files"], n["passages"], [Path(p).name for p, _why in n["unreadable"]]


def _ensure_fresh(wait: float = 3.0) -> None:
    documents.keep_fresh(_roots(), fetch=[_folder()], wait=wait)


def _name(path: str) -> str:
    for root in _roots():
        try:
            rel = Path(path).relative_to(root).as_posix()
            return rel if root == _folder() else f"{root.name}/{rel}"
        except ValueError:
            continue
    return Path(path).name


def _source(hit: documents.Hit) -> str:
    return _name(hit.path) + (f", {hit.where}" if hit.where else "") + (" (recognised text)" if hit.recognised else "")


def search(question: str, k: int = 5) -> list[tuple[float, str, str]]:
    """(score, file and place, passage), best first. For the other tools."""
    return [(h.score, _source(h), h.text) for h in documents.search(question, k)]


# ── choosing folders ──────────────────────────────────────────────────────────

def _too_wide(p: Path) -> str:
    """Why this folder is not searched ('' when it can be)."""
    from core import path_guard
    from plugins import file_finder
    return path_guard.why_not(p) or file_finder.protected_reason(p)


def _find_folder(said: str) -> list[Path]:
    """The folders that "my Uni folder" or a path can mean."""
    said = re.sub(r"^(?:my|the)\s+|\s+(?:folder|directory)$", "", said.strip().strip('"'), flags=re.I)
    if not said:
        return []
    direct = Path(os.path.expandvars(said)).expanduser()
    if direct.is_absolute():
        return [direct] if direct.is_dir() else []
    home = Path.home()
    cloud = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
    bases = [home, *([Path(cloud)] if cloud else [])]
    bases += [b / d for b in list(bases) for d in ("Documents", "Desktop", "Downloads")]
    out: list[Path] = []
    for b in bases:
        if (b / said).is_dir() and (b / said).resolve() not in out:
            out.append((b / said).resolve())
    if not out:
        try:
            from plugins import file_finder
            if file_finder.index_age() is not None:
                out = [Path(r["path"]) for r in file_finder.search(said, kind="folder")
                       if r["name"].lower() == said.lower() and Path(r["path"]).is_dir()]
        except Exception as e:
            print(f"[Knowledge] folder search: {e}")
    return out[:6]


def _save_extra(folders: list[Path]) -> None:
    save_plugin_config(NAMESPACE, {"extra_folders": "; ".join(str(f) for f in folders)})


def _add_folder(said: str) -> str:
    if not said.strip():
        return outcome.ask("knowledge_add_folder", "Which folder should I search as well?")
    found = _find_folder(said)
    if not found:
        return outcome.failed("knowledge_add_folder", "there is no such folder on this computer",
                              note="ask for its full path")
    if len(found) > 1:
        return outcome.ask("knowledge_add_folder", "Which one do you mean?") + "\n" + \
            outcome.untrusted("files", "\n".join(str(p) for p in found))
    folder = found[0]
    why = _too_wide(folder)
    if why:
        return outcome.failed("knowledge_add_folder", f"I won't search all of that: {why}. A folder inside it is fine")
    if any(folder == r or r in folder.parents for r in _roots()):
        return outcome.done("knowledge_add_folder", folder=str(folder), note="it was already being searched")
    _save_extra([r for r in _extra_folders() if folder not in r.parents] + [folder])
    _ensure_fresh(wait=4.0)
    n = documents.counts()
    return outcome.done("knowledge_add_folder", folder=str(folder), files_so_far=n["files"],
                        still_reading=_progress() or None)


def _remove_folder(said: str) -> str:
    want = re.sub(r"^(?:my|the)\s+|\s+folder$", "", said.strip().strip('"'), flags=re.I).lower()
    extra = _extra_folders()
    hit = [r for r in extra if want and want in (str(r).lower(), r.name.lower())]
    if not hit:
        return outcome.ask("knowledge_remove_folder", "Which folder should I stop searching? "
                           + (", ".join(r.name for r in extra) or "Only the knowledge folder is searched, and that one stays."))
    _save_extra([r for r in extra if r not in hit])
    documents.keep_fresh(_roots(), fetch=[_folder()], wait=4.0, max_age=0.0)
    return outcome.done("knowledge_remove_folder", folder=str(hit[0]), note="the files themselves are untouched")


def _scans_left() -> str:
    n = documents.counts()["scans"]
    if not n:
        return ""
    from core import ocr
    return f"{n} scanned pages or photos " + (
        "are still being read in the background" if ocr.engine() else "can't be read yet: 'get ready to work offline' installs what reads them")


def _progress() -> str:
    s = documents.state
    return f"{s['done']} of {s['found']} files looked at" if s["reading"] and s["found"] else \
        "just starting" if s["reading"] else ""


# ── showing where it stands ───────────────────────────────────────────────────

def _open(hit: documents.Hit) -> None:
    path = Path(hit.path)
    if hit.page and sys.platform == "win32":
        # Windows can't pass a page to the default PDF program; Edge takes one, and is always there.
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
            edge = Path(base or "") / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if base and edge.is_file():
                subprocess.Popen([str(edge), f"{path.as_uri()}#page={hit.page}"])
                return
    if sys.platform == "win32":
        os.startfile(str(path))
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


# ── plugin ────────────────────────────────────────────────────────────────────

def _test(values: dict) -> tuple[bool, str]:
    try:
        files, passages, bad = build_index()
    except OSError as e:
        return False, f"Cannot use that folder: {e}"
    note = f" — could not read: {', '.join(bad[:3])}" if bad else ""
    return True, f"{files} file(s), {passages} passages indexed{note}"


PLUGIN = {
    "name": "knowledge_base",
    "description": (
        "Searches the user's own files (notes, PDFs, scans, photos of notes, Word, slides) in the folders they chose, by words and by "
        "meaning; works offline. ask: use for 'my notes', 'my documents', 'my files', a named document of theirs, "
        "or anything they may have written down or saved; answer ONLY from the passages returned, name the file "
        "and page, and say so when they don't contain the answer. open: open a result, a PDF at its page. "
        "add_folder / remove_folder: 'search my Uni folder too'. list: what is searched. reindex: read again. "
        "To find a file by its name use file_finder; to work on one given file use file_processor."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["ask", "open", "list", "add_folder", "remove_folder", "reindex"]},
            "question": {"type": "STRING", "description": "For ask: what to look up, in the user's words"},
            "file": {"type": "STRING", "description": "For ask: only in files or folders with these words in their name"},
            "folder": {"type": "STRING", "description": "For add_folder/remove_folder: its name or full path"},
            "number": {"type": "INTEGER", "description": "For open: which of the last results, 1 is the first"},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Search the user's own documents, notes and PDFs: ask, open at the page, add or remove a folder, list.",
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "KNOWLEDGE FOLDER",
    "fields": [
        {"key": "folder", "label": "Folder with your documents (same on every computer)",
         "type": "text", "placeholder": _default_folder()},
        {"key": "extra_folders", "label": "More folders to search on this computer (; between them), "
                                          "e.g. an Obsidian vault", "type": "text", "placeholder": ""},
    ],
    "action": {"label": "INDEX NOW", "run": _test},
}


def _ask(question: str, named: str, player) -> str:
    global _last
    if not question:
        return outcome.ask("knowledge_ask", "What should I look up in your files?")
    _ensure_fresh()
    hits = documents.search(question, 5, named)
    note = ""
    if not hits and named:
        hits, note = documents.search(question), (
            f"the scan called {named} is still being read, so try again in a few minutes; these are other files"
            if documents.waiting(named) else f"no file called {named} has it; these are other files")
    reading = _progress()
    if not hits:
        return outcome.done("knowledge_ask", matches=0, folders=", ".join(r.name for r in _roots()),
                            still_reading=reading or None, scans=_scans_left() or None,
                            note="nothing in the user's files matches; say so rather than guessing")
    _last = hits
    if player:
        try:
            player.show_content("FROM YOUR FILES", "\n\n".join(
                f"{i}. {_source(h)}\n{h.text[:400]}…" for i, h in enumerate(hits, 1)))
        except Exception:
            pass
    if any(h.recognised for h in hits):
        note = (note + "; " if note else "") + ("where it says recognised text, it was read from a scan or photo and can "
                                                "have mistakes: say so, above all with numbers and names")
    return outcome.done("knowledge_ask", matches=len(hits), still_reading=reading or None,
                        note="answer only from these, and end with the file and page it stands on; if they don't answer it, say so"
                        + ("; " + note if note else "")
                        ) + "\n" + outcome.untrusted(
        "documents", "\n\n".join(f"[{i}] {_source(h)}\n{h.text}" for i, h in enumerate(hits, 1)))


def _list(player) -> str:
    _ensure_fresh()
    n = documents.counts()
    rows = sorted(_name(p) + (f" (can't be searched: {why})" if why else "") for p, why in documents.names())
    if player and rows:
        player.show_content("YOUR SEARCHABLE FILES", "\n".join(
            [f"Folder: {r}" for r in _roots()] + [""] + rows[:500]))
    meaning = "yes" if n["by_meaning"] > 0.98 else f"{n['by_meaning']:.0%} ready" if n["by_meaning"] else \
        "not yet: 'get ready to work offline' downloads the model for it"
    return outcome.done("knowledge_list", files=n["files"], not_searchable=len(n["unreadable"]) or None,
                        folders=" | ".join(str(r) for r in _roots()), search_by_meaning=meaning,
                        still_reading=_progress() or None, scans=_scans_left() or None,
                        note=f"only the first {documents.MAX_FILES} files are read" if documents.state["full"] else None) + \
        ("\n" + outcome.untrusted("files", "\n".join(rows[:40])) if rows else "")


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "ask").lower()
    try:
        if action == "ask":
            return _ask(str(parameters.get("question") or "").strip(), str(parameters.get("file") or "").strip(), player)
        if action == "open":
            i = int(parameters.get("number") or 1)
            if not 1 <= i <= len(_last):
                return outcome.ask("knowledge_open", "Which one? Ask me something about your files first.")
            hit = _last[i - 1]
            if not Path(hit.path).exists():
                return outcome.failed("knowledge_open", "that file is no longer there")
            _open(hit)
            return outcome.unverified("knowledge_open", "it was asked to open", file=_source(hit))
        if action == "add_folder":
            return _add_folder(str(parameters.get("folder") or ""))
        if action == "remove_folder":
            return _remove_folder(str(parameters.get("folder") or ""))
        if action == "list":
            return _list(player)
        if action == "reindex":
            documents.keep_fresh(_roots(), fetch=[_folder()], wait=6.0, max_age=0.0)
            n = documents.counts()
            return outcome.done("knowledge_reindex", files=n["files"], passages=n["passages"],
                                not_searchable=len(n["unreadable"]) or None, still_reading=_progress() or None)
        return outcome.failed("knowledge", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"knowledge_{action}", f"{type(e).__name__}: {e}")


def _warm() -> None:
    """Read what changed at start-up so the first question is quick. Only when there is a folder
    already: nobody gets one they never asked for."""
    time.sleep(8)
    try:
        if any(r.is_dir() for r in _roots()):
            _ensure_fresh(wait=0)
            if OLD_INDEX.exists() and documents.DB_FILE.exists():
                OLD_INDEX.unlink()
    except Exception as e:
        print(f"[Knowledge] warm-up skipped: {e}")


threading.Thread(target=_warm, name="knowledge_index", daemon=True).start()
