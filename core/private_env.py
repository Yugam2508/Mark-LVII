"""
core/private_env.py — run a script with the Python Jarvis was installed into.

install-windows.ps1 puts Jarvis's packages in Jarvis\\.venv. `python setup.py` or
`python jarvis_sync.py now` typed by hand used to start whichever Python Windows finds
first: packages went into the wrong one, or the script stopped at a missing module.
Now those scripts hand themselves over to .venv when there is one.

Standard library only: it runs before anything is known to be installed.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def python(repo: Path = REPO) -> Path | None:
    """The private environment's python, or None when there is none."""
    for name in (".venv", "venv"):
        for rel in ("Scripts/python.exe", "bin/python"):
            p = repo / name / rel
            if p.exists():
                return p
    return None


def _inside(exe: Path) -> bool:
    return Path(sys.prefix).resolve() == exe.parent.parent.resolve()


def _works(exe: Path) -> bool:
    try:
        return subprocess.run([str(exe), "-c", "pass"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def hop(script: str, repo: Path = REPO) -> None:
    """Call first thing in a script. Runs it again inside the private environment and exits
    with its result; returns when already there, or when there is no environment to use."""
    exe = python(repo)
    if exe is None or _inside(exe) or os.environ.get("JARVIS_NO_HOP"):
        return
    if not _works(exe):
        print(f"The private Python in {exe.parent.parent} no longer works (was Python uninstalled?).\n"
              "Run install-windows.ps1 again to repair it. Carrying on with "
              f"{sys.executable}.\n")
        return
    env = {**os.environ, "JARVIS_NO_HOP": "1"}
    sys.stdout.flush()
    try:
        code = subprocess.run([str(exe), str(Path(script).resolve()), *sys.argv[1:]], env=env).returncode
    except KeyboardInterrupt:
        code = 130
    sys.exit(code)
