"""
Self-tests for how merged changes get their Mark (core/changes.py).

    python -m core._changes_tests
"""
from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from core import changes, edition

SOURCE = (changes.ROOT / "core" / "edition.py").read_text(encoding="utf-8")


def _read(source: str) -> dict:
    ns: dict = {}
    exec(compile(source, "edition.py", "exec"), ns)
    return ns


def test_the_changelog_is_in_order():
    versions = [e["version"] for e in edition.CHANGELOG]
    assert versions[0] == edition.MARK and len(set(versions)) == len(versions), versions[:4]
    value = {edition.roman(n): n for n in range(1, edition.MARK_NUMBER + 1)}
    marks = [value[v] for v in versions if not v[:1].isdigit()]
    assert marks == sorted(marks, reverse=True), "a Mark is out of order"


def test_no_key_in_the_code():
    """The phone build refuses anything shaped like a Google key, but only runs when android/ changes. Write a made-up
    key in two pieces."""
    if not (changes.ROOT / ".git").exists():
        return
    found = subprocess.run(["git", "grep", "-nIlE", r"AIza[0-9A-Za-z_-]{35}|AQ\.[0-9A-Za-z_-]{40,}"],
                           cwd=changes.ROOT, capture_output=True, text=True).stdout.split()
    assert not found, f"looks like a key: {found}"


def test_the_waiting_files_say_something():
    for p in changes.waiting():
        assert changes.items(p.read_text(encoding="utf-8")), f"{p.name} is empty"


def test_bullets():
    assert changes.items("# Title\n\n- one\n  goes on\n* two\n\nplain\ntext\n") == ["one goes on", "two", "plain text"]
    assert changes.items("\ufeff\n# only a heading\n") == []


def test_numbering_keeps_the_rest():
    nasty = 'say "hi" \\ {x} """ \u2028 \U0001f600 é'
    new = _read(changes.number(SOURCE.replace("\n", "\r\n"), [["first"], [nasty, "b"]], "2027-01-02"))
    n = edition.MARK_NUMBER
    assert new["MARK_NUMBER"] == n + 2 and new["DATE"] == "2027-01-02" and new["MARK"] == edition.roman(n + 2)
    top, below = new["CHANGELOG"][:2]
    assert top == {"version": edition.roman(n + 2), "date": "2027-01-02", "items": [nasty, "b"]}
    assert below["version"] == edition.roman(n + 1) and below["items"] == ["first"]
    assert new["CHANGELOG"][2:] == edition.CHANGELOG


def test_the_updater_can_read_it():
    # plugins/updater.py reads the new version without running it
    new = changes.number(SOURCE, [["x"]], "2027-01-02")
    found = {n.targets[0].id: ast.literal_eval(n.value) for n in ast.parse(new).body
             if isinstance(n, ast.Assign) and n.targets[0].id in ("MARK_NUMBER", "CHANGELOG")}
    assert found["MARK_NUMBER"] == edition.MARK_NUMBER + 1 and found["CHANGELOG"][0]["items"] == ["x"]


def test_merge_order_decides():
    if not shutil.which("git"):
        print("      (no git here)")
        return
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        root = Path(d)
        (root / "changes").mkdir()
        (root / "core").mkdir()
        (root / "core" / "edition.py").write_text(SOURCE, encoding="utf-8", newline="\n")
        (root / "changes" / "README.md").write_text("- not a change", encoding="utf-8")

        def git(*args, at=0):
            env = {**os.environ, "GIT_COMMITTER_DATE": f"{1700000000 + at} +0000", "GIT_AUTHOR_DATE": "1600000000 +0000"}
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "-c", "commit.gpgsign=false", *args],
                           cwd=root, env=env, check=True, capture_output=True)
        git("init", "-q")
        for at, name in ((1, "zebra"), (2, "apple"), (3, "empty")):
            (root / "changes" / f"{name}.md").write_text("" if name == "empty" else f"- {name}", encoding="utf-8")
            git("add", "-A", at=at)
            git("commit", "-qm", name, at=at)
        assert changes.apply(root) == ["zebra", "apple"]
        new = _read((root / "core" / "edition.py").read_text(encoding="utf-8"))
        assert [e["items"] for e in new["CHANGELOG"][:2]] == [["apple"], ["zebra"]]
        assert [p.name for p in (root / "changes").iterdir()] == ["README.md"]
        before = (root / "core" / "edition.py").read_bytes()
        assert changes.apply(root) == [] and (root / "core" / "edition.py").read_bytes() == before


def _main() -> int:
    failed = 0
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_")]
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception as e:
            failed += 1
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
    print(f"{len(tests) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
