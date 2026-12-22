"""
The cloud server's file list:  python -m core._cloud_install_tests

`python -m core.cloud deploy` sends only MANIFEST. This copies exactly those files to an empty
folder and runs the import check the installer runs there, so a new import in a shared
module that nobody added to the list fails here and not on the server.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import cloud   # noqa: E402


def main() -> int:
    missing = [rel for rel in cloud.MANIFEST if not (cloud.BASE_DIR / rel).is_file()]
    if missing:
        print("FAIL files in MANIFEST that don't exist: " + ", ".join(missing))
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        for rel in cloud._files():
            target = Path(tmp) / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cloud.BASE_DIR / rel, target)
        p = subprocess.run([sys.executable, "-B", "-c", cloud._IMPORT_CHECK_CODE, *cloud.IMPORT_CHECK],
                           cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    print("ok   the server's copy imports" if p.returncode == 0 else "FAIL " + p.stderr[-1500:])
    return 1 if p.returncode else 0


if __name__ == "__main__":
    raise SystemExit(main())
