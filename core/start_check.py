"""
core/start_check.py — does this version of Jarvis start on this PC?

    python -m core.start_check

install-windows.ps1 runs it after an update, while the version from before can still be put back.
It loads everything the window needs, without opening it, talking to anyone or changing a setting.
What only goes wrong later is core/update_guard.py's job. Exit code 0 means yes.
"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path


def main() -> int:
    os.environ.update(QT_QPA_PLATFORM="offscreen", JARVIS_NO_LOG_FILE="1", JARVIS_SYNC_NO_THREAD="1")
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    try:
        import main as app
        app.JarvisLive, app.JarvisUI            # noqa: B018
    except BaseException:                       # a SystemExit on import is a failure too
        traceback.print_exc()
        return 1
    print("   It starts.")
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)                              # don't wait for threads the modules started
