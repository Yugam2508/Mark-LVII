"""
core/changes.py — gives every merged change its Mark.

    python -m core.changes            number what is waiting in changes/
    python -m core.changes --pages    write CHANGELOG.md and docs/WHAT_TO_SAY.md again
    python -m core.changes --check    only say what is waiting; exit 1 if a file is empty

Each pull request brings its own changes/<name>.md, a few bullets (see
changes/README.md). On main, .github/workflows/mark.yml runs this: every file
becomes one entry at the top of CHANGELOG in core/edition.py, MARK_NUMBER goes up
by one for each, and the file is deleted. The order is the order they were merged.
It also writes the two pages that come from the code: CHANGELOG.md, from that list,
and docs/WHAT_TO_SAY.md, from core/abilities.py. `--pages` writes only those.
Needs nothing but Python and git.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_OWNER_TIME = timezone(timedelta(hours=8))      # the date the owner sees; GitHub's machines run on UTC
_NUMBER = re.compile(r"^MARK_NUMBER = (\d+).*$", re.M)
_DATE = re.compile(r'^DATE = "[^"]*"', re.M)
_TOP = "CHANGELOG = [\n"


def waiting(root: Path = ROOT) -> list[Path]:
    """The files that have no Mark yet, first merged first."""
    files = [p for p in sorted((root / "changes").glob("*.md")) if p.name.lower() != "readme.md"]
    return sorted(files, key=lambda p: _merged_at(p, root))


def _merged_at(path: Path, root: Path) -> int:
    """When it reached this branch. A file that isn't committed yet comes last."""
    try:
        out = subprocess.run(["git", "log", "--first-parent", "--diff-filter=A", "-1", "--format=%ct", "--",
                              path.relative_to(root).as_posix()], cwd=root, capture_output=True, text=True, timeout=60).stdout
        return int(out.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return sys.maxsize


def items(text: str) -> list[str]:
    """The bullets of one file. Text without bullets counts too, a paragraph each; headings don't."""
    out: list[str] = []
    fresh = True
    for line in text.lstrip("\ufeff").splitlines():
        words = line.strip()
        if not words or words.startswith("#"):
            fresh = True
            continue
        bullet = re.match(r"[-*•]\s+", words)
        if bullet or fresh or not out:
            out.append(words[bullet.end():] if bullet else words)
        else:
            out[-1] += " " + words
        fresh = False
    return [i for i in out if i.strip()]


def number(source: str, entries: list[list[str]], date: str) -> str:
    """core/edition.py with one new Mark for each of `entries`, oldest first."""
    from core.edition import roman
    source = source.replace("\r\n", "\n")
    found = _NUMBER.search(source)
    if not found or source.count(_TOP) != 1 or not _DATE.search(source):
        raise ValueError("core/edition.py no longer has the lines this looks for")
    mark = int(found.group(1))
    for bullets in entries:
        mark += 1
        lines = "".join(f"        {json.dumps(i, ensure_ascii=False)},\n" for i in bullets)
        entry = f'    {{"version": "{roman(mark)}", "date": "{date}", "items": [\n{lines}    ]}},\n'
        source = source.replace(_TOP, _TOP + entry, 1)
    source = _NUMBER.sub(f"MARK_NUMBER = {mark}                     # <- raised by core/changes.py after each merge", source, count=1)
    return _DATE.sub(f'DATE = "{date}"', source, count=1)


def apply(root: Path = ROOT) -> list[str]:
    """Number everything waiting; the names that got a Mark."""
    files = waiting(root)
    texts = {p: items(p.read_text(encoding="utf-8", errors="replace")) for p in files}
    named = [p for p in files if texts[p]]
    if named:
        edition = root / "core" / "edition.py"
        new = number(edition.read_text(encoding="utf-8"), [texts[p] for p in named],
                     datetime.now(_OWNER_TIME).strftime("%Y-%m-%d"))
        compile(new, "core/edition.py", "exec")         # never leave a file Jarvis can't start with
        edition.write_text(new, encoding="utf-8", newline="\n")
    for p in files:
        p.unlink()
    return [p.stem for p in named]


def changelog_page(entries: list[dict]) -> str:
    """CHANGELOG as Markdown, newest first."""
    out = ["# Changelog", "", "Every update raises the Mark by one. This page is written by `core/changes.py`; don't edit it by hand.", ""]
    for e in entries:
        name = e["version"] if e["version"][:1].isdigit() else f"Mark {e['version']}"
        out += [f"## {name} ({e['date']})", "", *(f"- {i}" for i in e["items"]), ""]
    return "\n".join(out)


def phrases_page() -> str:
    """What Jarvis can do, as things to say: the F1 list as Markdown."""
    from core.abilities import ABILITIES, KEYS
    out = ["# What to say", "", "Say these, or type them. An ellipsis is yours to fill in, and other words for the same thing work too.",
           "In Jarvis, F1 shows this list and \"what can you do with …?\" searches it. Some lines need setting up first:",
           "see [ADDONS.md](ADDONS.md).", "", f"Keys: {KEYS}", "",
           "This page is written from `core/abilities.py`; don't edit it by hand.", ""]
    for topic, rows in ABILITIES:
        out += [f"## {topic.capitalize().replace('pc', 'PC')}", "", *(f"- {phrase}" for phrase, _ in rows), ""]
    return "\n".join(out)


def write_pages(root: Path = ROOT) -> None:
    source = (root / "core" / "edition.py").read_text(encoding="utf-8")
    ns: dict = {}
    exec(compile(source, "core/edition.py", "exec"), ns)        # the file as it is now, not the one already imported
    (root / "CHANGELOG.md").write_text(changelog_page(ns["CHANGELOG"]), encoding="utf-8", newline="\n")
    if (root / "docs").is_dir():
        (root / "docs" / "WHAT_TO_SAY.md").write_text(phrases_page(), encoding="utf-8", newline="\n")


def main(argv: list[str]) -> int:
    if "--check" in argv:
        bad = [p.name for p in waiting() if not items(p.read_text(encoding="utf-8", errors="replace"))]
        for p in waiting():
            print(f"{p.name}: {'empty' if p.name in bad else 'ok'}")
        return 1 if bad else 0
    if "--pages" not in argv:
        print(", ".join(apply()) or "nothing waiting")
    write_pages()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
