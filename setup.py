"""
Jarvis — setup. Run it once after downloading, and again after a `git pull`.

Installs the Python dependencies for THIS operating system only: the OS-specific
packages in requirements.txt carry `sys_platform` markers, so a macOS or Linux
user never pulls Windows-only libraries (and vice-versa). Then it fetches the
Playwright browsers needed for web automation (current-OS builds only) and
faster-whisper, which lets Jarvis hear on this PC that you have finished speaking.

`python setup.py --check` only prints the setup checklist (core/doctor.py): what is
done on this computer and the one command or click that does each thing left.

When Jarvis has a private Python (.venv, made by install-windows.ps1), this runs in that one
whichever `python` was typed.

Two things it deliberately does NOT install:
  * the optional local wake word ("Hey Jarvis") — one-click, opt-in, from
    ⚙ → WAKE WORD inside the app;
  * anything for the avatar — the holographic head renders in software on the
    PyQt6 and numpy already listed here. No GPU, no OpenGL, no extra packages.
"""
import platform
import subprocess
import sys
from pathlib import Path

OS = platform.system()  # "Windows" | "Darwin" | "Linux"
HERE = Path(__file__).resolve().parent

MIN_PY = (3, 11)        # hard floor: below this the syntax used here won't parse
MAX_PY = (3, 13)        # highest version this is actually tested on


def _run(label: str, args: list[str]) -> None:
    print(f"\n▶ {label}", flush=True)
    subprocess.run(args, check=True, cwd=str(HERE))


def _mark() -> str:
    """"Mark CVIII (108)", read from the code that is on disk now."""
    sys.path.insert(0, str(HERE))
    from core import edition
    return f"Mark {edition.MARK} ({edition.MARK_NUMBER})"


def _wait_until_closed() -> None:
    """Windows can't replace the files of a running program, so pip fails halfway when Jarvis is open."""
    try:
        sys.path.insert(0, str(HERE))
        from core import single
        while single.running():
            if not sys.stdin or not sys.stdin.isatty():
                print("\n⚠️  Jarvis is running. If a package can't be replaced, quit it and run this again.")
                return
            input("\n⏸  Jarvis is running. Right-click its tray icon, Quit, then press Enter here… ")
    except (OSError, EOFError):
        pass


def _install_packages() -> None:
    try:
        _run("Installing Python packages (a few minutes the first time)…",
             [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
              "-r", str(HERE / "requirements.txt")])
    except subprocess.CalledProcessError:
        print("\n❌ Some packages did not install. The reason is in the last red lines above. Usual causes:")
        print("     • no internet, or a VPN or company network blocking pypi.org")
        print("     • Jarvis is still running (\"Access is denied\"): quit it from the tray icon")
        print("     • the disk is full (this needs about 3 GB)")
        print("   Fix that and run the same command again. It carries on where it stopped.")
        sys.exit(1)


def _install_quick_replies() -> bool:
    """faster-whisper (core/voice_rules.py). Not in requirements.txt, because Jarvis works without
    it and a PC where it can't be installed must still get everything else."""
    try:
        _run("Installing local speech recognition, for faster spoken replies…",
             [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "faster-whisper"])
        return True
    except (subprocess.CalledProcessError, OSError):
        return False


def _install_scan_reader() -> None:
    """core/ocr.py: reads scanned PDFs and photos of notes. Optional for the same reason."""
    sys.path.insert(0, str(HERE))
    from core import ocr
    try:
        for args in ocr.pip_arguments():
            _run("Installing the reader for scans and photos…", [sys.executable, "-m", "pip", *args])
    except (subprocess.CalledProcessError, OSError):
        print("\n⚠️  The reader for scans did not install. Everything else works; "
              "\"get ready to work offline\" tries again.")


def _check_python() -> None:
    """Fail immediately and clearly rather than deep inside a pip resolver.

    A wrong interpreter is the single most common way this install goes sideways,
    and the error it produces on its own names a wheel, not the real problem.
    """
    v = sys.version_info[:2]
    if v > MAX_PY:
        # Newer is a warning, not a wall. Turning away someone who installed
        # today's Python is a worse first impression than a version that
        # turns out to work fine, and if a wheel really is missing pip says
        # so plainly.
        print(f"\n⚠️  Python {v[0]}.{v[1]} is newer than the "
              f"{MAX_PY[0]}.{MAX_PY[1]} this is tested on. Continuing — if a "
              f"package has no wheel yet, install Python "
              f"{MAX_PY[0]}.{MAX_PY[1]} and run setup with that.")
        return
    if v < MIN_PY:
        print(f"\n❌ Python {v[0]}.{v[1]} detected — Jarvis needs at "
              f"least Python {MIN_PY[0]}.{MIN_PY[1]}.")
        print("   Install a supported version and run setup with it, e.g.:")
        print(f"     py -{MIN_PY[0]}.{MIN_PY[1]} setup.py        (Windows)")
        print(f"     python{MIN_PY[0]}.{MIN_PY[1]} setup.py      (macOS / Linux)")
        sys.exit(1)


def _check_assets() -> None:
    """The avatar's face is a shipped file; a truncated clone should say so."""
    face = HERE / "core" / "face_model.obj"
    if not face.exists() or face.stat().st_size < 4096:
        print(
            "\n⚠️  core/face_model.obj is missing or truncated — the avatar will "
            "fall back to the plain glowing core.\n"
            "    Re-clone the repository, or fetch that one file again."
        )


def main() -> None:
    _check_python()
    print(f"⚙  Jarvis setup — {_mark()}, {OS or 'unknown system'}, "
          f"Python {sys.version_info[0]}.{sys.version_info[1]}")
    _wait_until_closed()

    # requirements.txt filters OS-specific extras by itself via pip markers.
    _install_packages()
    quick_replies = _install_quick_replies()
    _install_scan_reader()

    # Chromium covers Chrome/Edge/Opera/Brave/Vivaldi; Firefox for Firefox.
    # (Safari automation additionally needs: python -m playwright install webkit)
    # Not fatal: these are a few hundred megabytes from a CDN that a corporate
    # network or a flaky connection can refuse, and everything except browser
    # automation works without them. Failing the whole install there would send
    # a user away from a working app.
    try:
        _run("Installing Playwright browsers (chromium + firefox)…",
             [sys.executable, "-m", "playwright", "install", "chromium", "firefox"])
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        print(f"\n⚠️  Playwright browsers were not installed ({e}).")
        print("    Everything except browser automation works. Retry later with:")
        print(f'    {sys.executable} -m playwright install chromium firefox')

    _check_assets()

    # ── OS-specific post-install notes ────────────────────────────────────────
    if OS == "Windows":
        try:
            import win32com.client  # noqa: F401
        except ImportError:
            postinstall = Path(sys.executable).parent / "Scripts" / "pywin32_postinstall.py"
            print(
                "\n⚠️  pywin32 did not register correctly — desktop-shortcut "
                "creation will use a slower fallback. To fix it, run:\n"
                f'    "{sys.executable}" -m pip install --force-reinstall pywin32\n'
                f'    "{sys.executable}" "{postinstall}" -install'
            )
    elif OS == "Linux":
        print(
            "\nℹ️  Linux note — a few voice-controlled OS actions shell out to "
            "native tools. Install the ones you'll use via your package manager:\n"
            "    • volume      → pulseaudio-utils   (pactl)\n"
            "    • brightness  → brightnessctl\n"
            "    • reminders   → systemd (systemd-run) or 'at'\n"
            "    • open URLs   → xdg-utils          (xdg-open)"
        )
    elif OS == "Darwin":
        print(
            "\nℹ️  macOS note — volume, brightness and reminders use the built-in "
            "'osascript' / LaunchAgents, so no extra tools are required.\n"
            "    For Safari automation only: python -m playwright install webkit"
        )

    print(f"\n✅ Setup complete: {_mark()}")
    if not quick_replies:
        print("⚠️  faster-whisper did not install (the reason is above). Everything works, but spoken")
        print("    replies start about half a second later. To try again, run this same command.")
    if not _has_key():
        print("   Start it with:  python main.py")
        print("   The first screen brings everything over from your other PC, or takes a free Gemini key.")
    print("   In the app: Ctrl+K for every command, F1 for everything you can say.")
    _checklist()


def _has_key() -> bool:
    try:
        from core import doctor
        return doctor._api_key()[0] == doctor.OK
    except Exception:
        return False


def _checklist() -> int:
    """What's done and what's left (core/doctor.py). Never fails the install."""
    try:
        sys.path.insert(0, str(HERE))
        from core import doctor
        return doctor.print_report(network=True)
    except Exception as e:
        print(f"\n(setup checklist skipped: {e})")
        return 0


if __name__ == "__main__":
    for _s in ("stdout", "stderr"):          # a Windows console on an old code page can't print ✅
        try:
            getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    sys.path.insert(0, str(HERE))
    from core import private_env
    private_env.hop(__file__)
    if "--check" in sys.argv:
        sys.exit(_checklist())
    main()
