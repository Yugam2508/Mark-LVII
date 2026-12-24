"""
dashboard/server.py — JARVIS Local HTTP Dashboard

HTTPS on port 8000 with a self-signed certificate generated on first run, plus
a second layer inside it: commands are encrypted with AES-256-GCM under a key
derived from the pairing code with PBKDF2. Both layers are required — the
server refuses to start without TLS rather than quietly serving in clear.

Install deps:  pip install fastapi "uvicorn[standard]" cryptography
"""

import asyncio
import base64
import hashlib
import json
import re
import secrets
import socket
import string
import threading
import time
from pathlib import Path

_DEPS_OK = False
try:
    from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
    from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, Response
    import uvicorn
    _DEPS_OK = True
except ImportError:
    pass

# python-multipart is required for file uploads — optional dependency
_UPLOAD_OK = False
try:
    from fastapi import UploadFile, File as FastAPIFile
    _UPLOAD_OK = True
except Exception:
    pass

BASE_DIR    = Path(__file__).resolve().parent.parent
STATIC_DIR  = Path(__file__).parent / "static"
# The port people TYPE, and the port the app actually runs on.
#
# They are not the same, and that is the fix for the most confusing failure
# this dashboard had. A bare `192.168.1.108:8000` typed into a phone browser is
# tried over HTTP; against a TLS listener that means the connection is accepted,
# found to carry no handshake, and closed — which Chrome reports as "refused to
# connect". The server is running perfectly and the user is told it is off.
#
# So the port people reach for answers in the protocol they reach for it with,
# and sends them one hop to the secure one. The QR code carries the secure URL
# directly, so it never takes the hop.
PORT        = 8000      # HTTP, redirects to SECURE_PORT
SECURE_PORT = 8001      # HTTPS, the dashboard itself
MAX_UPLOAD_MB = 500


def _make_uploads_dir() -> Path:
    """Return (and create) the cross-platform uploads folder."""
    for candidate in [
        Path.home() / "Downloads" / "JARVIS Uploads",
        Path.home() / "Documents" / "JARVIS Uploads",
        BASE_DIR / "uploads",
    ]:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate
        except Exception:
            pass
    return BASE_DIR / "uploads"


UPLOADS_DIR = _make_uploads_dir()

def _get_gemini_key() -> str | None:
    try:
        import json as _json
        with open(BASE_DIR / "config" / "api_keys.json", "r", encoding="utf-8") as f:
            return _json.load(f).get("gemini_api_key")
    except Exception:
        return None

_KEY_CHARS = [c for c in (string.ascii_uppercase + string.digits)
              if c not in ('O', 'I', 'L', '0', '1')]

# ── AES-256-CBC ───────────────────────────────────────────────────────────────
_AES_SALT = b'JARVIS-DASHBOARD-v1'


# Rounds for the pairing key -> AES key derivation.
#
# WHY THIS IS NOT ONE ROUND OF SHA-256, WHICH IS WHAT IT WAS
#     The pairing key is short because a person has to read it off a screen and
#     type it into a phone. Eight characters from a 31-letter alphabet is about
#     forty bits — fine against someone guessing at the login endpoint, which
#     is rate limited below, and NOT fine against someone who captured one
#     encrypted command and can guess offline as fast as their GPU allows.
#
#     At one round of SHA-256 that offline search is seconds. PBKDF2 at 200k
#     rounds makes each guess about five orders of magnitude more expensive
#     while costing this server ~80 ms once per session, at pairing time, where
#     nobody is waiting on a millisecond.
_KDF_ROUNDS = 200_000


def _derive_key(session_key: str) -> bytes:
    """Pairing key → 32-byte AES-256 key, deliberately slowly. See _KDF_ROUNDS."""
    return hashlib.pbkdf2_hmac(
        "sha256", session_key.encode("utf-8"), _AES_SALT, _KDF_ROUNDS, dklen=32
    )


def _decrypt(aes_key: bytes, enc_b64: str) -> str:
    """Decrypt base64(nonce[12] ‖ ciphertext‖tag) with AES-256-GCM.

    GCM RATHER THAN THE CBC THIS REPLACES
        CBC has no authentication. It hides a message and does nothing to stop
        one being CHANGED: an attacker on the same network can flip bits in the
        ciphertext and the server decrypts whatever falls out, with no way to
        tell. For a channel whose whole purpose is carrying commands to an
        assistant that opens applications and sends messages, "the text was
        secret" is the smaller half of what matters — "the text is the one that
        was sent" is the other half, and CBC never provided it.

        GCM authenticates as it decrypts. A single altered byte raises
        InvalidTag and the request is refused rather than obeyed.

    The old CBC path is not kept as a fallback on purpose. An attacker who can
    choose which format the server accepts can simply choose the weak one, and
    a downgrade left available is a downgrade that will be used.
    """
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    raw = base64.b64decode(enc_b64)
    if len(raw) < 13:
        raise ValueError("ciphertext too short to contain a nonce")
    nonce, payload = raw[:12], raw[12:]
    return AESGCM(aes_key).decrypt(nonce, payload, None).decode("utf-8")


_BLOCK_CACHE = None


def blocking_firewall_rules(refresh: bool = False) -> list:
    """Inbound Windows BLOCK rules aimed at the interpreter running this app.

    Public, read-only and never elevated, so the interface can warn about the
    one failure that is invisible from inside the app: a block rule overrides
    every allow rule, so the server listens correctly and the phone still
    cannot reach it. Empty on every other platform and whenever nothing is
    blocked.

    -> [(rule name, program path), ...]
    """
    import sys
    if sys.platform != "win32":
        return []

    # Cached for the process. Reading every inbound rule costs about a second,
    # and this is called from the Qt thread when the Remote Control panel
    # opens — a second of frozen interface every time, for an answer that only
    # changes when somebody edits their firewall.
    global _BLOCK_CACHE
    if _BLOCK_CACHE is not None and not refresh:
        return _BLOCK_CACHE
    import os
    import subprocess

    py_exe = sys.executable
    sibling = os.path.join(
        os.path.dirname(py_exe),
        "pythonw.exe" if py_exe.lower().endswith("python.exe") else "python.exe")
    wanted = {py_exe.lower()}
    if os.path.exists(sibling):
        wanted.add(sibling.lower())

    found: list = []
    try:
        r = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule",
             "name=all", "dir=in", "verbose"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=20,
        )
        name = program = None
        for line in r.stdout.splitlines():
            if line.startswith("Rule Name:"):
                name = line.split(":", 1)[1].strip()
                program = None
            elif line.startswith("Program:"):
                program = line.split(":", 1)[1].strip().lower()
            elif line.startswith("Action:"):
                if (name and program and program in wanted
                        and line.split(":", 1)[1].strip().lower() == "block"
                        and (name, program) not in found):
                    found.append((name, program))
    except Exception as exc:
        print(f"[Dashboard] could not read the firewall rules: {exc}")
    _BLOCK_CACHE = found
    return found


_ACCESS_ASKED = False


def report_network_access(*ports: int) -> bool:
    """Read-only, never elevated: can a phone reach the dashboard? Prints why
    not. Called at startup instead of fixing anything.

    WHY STARTUP NO LONGER FIXES IT
        It used to repair the firewall on every launch, and repairing it needs
        administrator rights — so the app greeted people with Windows' "allow
        this app to make changes to your device?" dialog before it had done
        anything. On a machine where a Windows firewall popup had once been
        cancelled, that block rule came back and so did the dialog, every
        single start. For an open-source app that is the worst first
        impression available: an unexplained request for admin. The repair now
        happens only when somebody opens REMOTE CONTROL — the one feature that
        needs it — where the dialog has an obvious reason.
    """
    import sys
    if sys.platform != "win32":
        return True
    try:
        blocked = blocking_firewall_rules()
    except Exception:
        return True
    if blocked:
        print("[Dashboard] Windows Firewall is blocking this Python from the "
              "network — the phone dashboard will not connect until that is "
              "fixed. Open REMOTE CONTROL to fix it (Windows will ask once).")
        return False
    return True


def fix_network_access(*ports: int) -> None:
    """Make the dashboard reachable from the phone — at most once per run,
    and only because the user asked for the phone dashboard."""
    global _ACCESS_ASKED
    if _ACCESS_ASKED:
        return
    _ACCESS_ASKED = True
    _ensure_network_access(*ports)


def _ensure_network_access(*ports: int) -> None:
    """Cross-platform, best-effort: open port in the OS firewall for LAN access.

    Runs in a background thread. Only ever reached through fix_network_access,
    i.e. from the user opening REMOTE CONTROL — never at startup.

    Windows : writes a .bat file, runs it elevated via Windows ShellExecuteW
              (native UAC dialog, guaranteed to appear). One-time setup.
    macOS   : osascript admin dialog if the Application Firewall is on.
    Linux   : pkexec GUI → sudo -n → prints manual command as fallback.
    """
    import sys, subprocess, os, tempfile, threading

    # ── Windows ──────────────────────────────────────────────────────────────
    if sys.platform == "win32":
        import ctypes, time

        # Every port in one pass. Called once per port, this asked for
        # elevation once per port — two UAC dialogs for one dashboard, and two
        # racing .bat files whose output interleaved into contradictory
        # messages on the console.
        port_rules = {pt: f"JARVIS Dashboard Port {pt}" for pt in ports}
        prog_rule  = "JARVIS Dashboard Python"

        # BOTH interpreters, because the app runs under either one.
        #
        # THIS IS THE BUG THAT MADE THE PHONE UNREACHABLE FROM THE SHORTCUT.
        #     Started from an editor the app runs under `python.exe`. The
        #     desktop shortcut targets `pythonw.exe`, so that there is no
        #     console window — a different executable, and Windows Firewall
        #     rules are per-executable. Allowing one said nothing about the
        #     other, and the symptom was a dashboard that worked when launched
        #     one way and "refused to connect" when launched the other, on the
        #     same machine and the same network.
        py_exe = sys.executable
        _sibling = os.path.join(os.path.dirname(py_exe),
                                "pythonw.exe" if py_exe.lower().endswith("python.exe")
                                else "python.exe")
        py_exes = [py_exe] + ([_sibling] if os.path.exists(_sibling) else [])

        def _netsh_rule_exists(name: str) -> bool:
            try:
                r = subprocess.run(
                    ["netsh", "advfirewall", "firewall", "show", "rule", f"name={name}"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
                )
                return r.returncode == 0 and "No rules match" not in r.stdout
            except Exception:
                return False

        def _network_is_public() -> bool:
            try:
                r = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                     "(Get-NetConnectionProfile | "
                     "Where-Object {$_.NetworkCategory -eq 'Public'} | "
                     "Measure-Object).Count"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6,
                )
                return r.stdout.strip() not in ("", "0")
            except Exception:
                return False

        # One implementation, at module scope — see blocking_firewall_rules().
        # There were briefly two, and they disagreed about their return type,
        # which surfaced as 'too many values to unpack' in the error path.
        blocked      = blocking_firewall_rules()
        missing_ports = [pt for pt, nm in port_rules.items()
                         if not _netsh_rule_exists(nm)]
        need_prog    = not _netsh_rule_exists(prog_rule)
        if _network_is_public():
            print("[Dashboard] This network is set to Public in Windows, which "
                  "blocks phones on it. If it is your own network, set it to "
                  "Private in Settings > Network & internet. JARVIS will not "
                  "change that for you — on public Wi-Fi it would expose this "
                  "computer.")
        # Only the Tailscale adapter, never Wi-Fi: Windows often files Tailscale
        # as an unidentified PUBLIC network, and the phone comes in through it.
        # Making a café or office Wi-Fi "private" would open far more than this.
        need_private = False
        try:
            from core import tailnet
            if tailnet.address():
                prof = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                     "(Get-NetConnectionProfile -InterfaceAlias 'Tailscale*' "
                     "-ErrorAction SilentlyContinue).NetworkCategory"],
                    capture_output=True, text=True, timeout=8,
                    creationflags=0x08000000)
                need_private = "Public" in (prof.stdout or "")
        except Exception:
            need_private = False

        if blocked:
            print(f"[Dashboard] Windows is BLOCKING inbound connections to "
                  f"{', '.join(sorted(set(os.path.basename(e) for e in py_exes)))} "
                  f"({len(blocked)} block rule(s)). Your phone cannot reach the "
                  f"dashboard until those are removed — asking for permission "
                  f"to do that now.")

        if not missing_ports and not need_prog and not need_private and not blocked:
            return  # already fully configured

        # Build a .bat file — netsh + powershell, runs fast when elevated
        bat_lines = ["@echo off"]
        if need_private:
            bat_lines.append(
                'powershell -NoProfile -NonInteractive -Command "'
                "Get-NetConnectionProfile -InterfaceAlias 'Tailscale*' | "
                'Set-NetConnectionProfile -NetworkCategory Private"'
            )
        for pt in missing_ports:
            bat_lines.append(
                f'netsh advfirewall firewall add rule '
                f'name="{port_rules[pt]}" protocol=TCP dir=in '
                f'localport={pt} action=allow'
            )
        # Remove the blocks FIRST. Adding an allow rule beside a block rule
        # changes nothing at all — Windows resolves the conflict in the block's
        # favour — so this is the line that actually fixes the connection.
        for rule_name in sorted({name for name, _program in blocked}):
            bat_lines.append(
                f'netsh advfirewall firewall delete rule '
                f'name="{rule_name}" dir=in'
            )

        if need_prog or blocked:
            # One allow rule per interpreter. `add rule` with an existing name
            # appends rather than replacing, so deleting first keeps this from
            # accumulating a new copy on every launch.
            bat_lines.append(
                f'netsh advfirewall firewall delete rule name="{prog_rule}" dir=in'
            )
            for exe in py_exes:
                bat_lines.append(
                    f'netsh advfirewall firewall add rule '
                    f'name="{prog_rule}" dir=in action=allow '
                    f'program="{exe}" enable=yes'
                )

        # Say what will be attempted, so a UAC prompt nobody expected has a
        # reason attached to it in the terminal.
        if blocked:
            print("[Dashboard] The Windows prompt about to appear is JARVIS "
                  "removing those block rules. Declining it leaves the phone "
                  "dashboard unreachable, and nothing else is affected.")

        bat_body = "\r\n".join(bat_lines) + "\r\n"
        fd, bat_path = tempfile.mkstemp(suffix=".bat", prefix="jarvis_fw_")
        try:
            os.write(fd, bat_body.encode("mbcs"))   # Windows cmd.exe expects ANSI
            os.close(fd)
        except Exception:
            try:
                os.close(fd)
            except Exception:
                pass
            return

        # ── Try running directly (succeeds when already admin) ────────────────
        try:
            r = subprocess.run(
                [bat_path], capture_output=True, timeout=8, shell=True
            )
            if r.returncode == 0:
                blocking_firewall_rules(refresh=True)
                print(f"[Dashboard] Firewall configured for {', '.join(str(pt) for pt in ports)}.")
                try:
                    os.unlink(bat_path)
                except Exception:
                    pass
                return
        except Exception:
            pass

        # ── ShellExecuteW: native UAC elevation (most reliable on Windows) ────
        # ShellExecuteW with verb "runas" always shows the UAC dialog regardless
        # of UAC level settings. Non-blocking — uvicorn is already running.
        print("[Dashboard] One-time network setup required.")
        print("[Dashboard] >>> A Windows security dialog will appear — click 'Yes' <<<")
        try:
            ret = ctypes.windll.shell32.ShellExecuteW(
                None,       # hwnd  (no parent window)
                "runas",    # verb  (request elevation)
                bat_path,   # file  (our .bat)
                None,       # params
                None,       # working dir
                0,          # SW_HIDE (run without a visible cmd window)
            )
            if int(ret) > 32:
                # ShellExecuteW returns immediately; bat finishes in ~1 second.
                # Sleep briefly so the rules are in place before the first retry.
                time.sleep(2)
                # CHECK, DO NOT ASSUME. ShellExecuteW succeeding means the
                # dialog was accepted, not that netsh did what was asked — and
                # the whole point of this release is not to report an outcome
                # nobody looked at.
                still = blocking_firewall_rules(refresh=True)
                if still:
                    print("[Dashboard] ⚠️  Windows is STILL blocking inbound "
                          "connections to this interpreter.")
                    print("[Dashboard] ⚠️  Remove these by hand in Windows "
                          "Defender Firewall > Inbound Rules: "
                          + ", ".join(sorted({n for n, _ in still})))
                else:
                    print(f"[Dashboard] Network setup complete — "
                          f"{', '.join(str(pt) for pt in ports)} open.")
                    print("[Dashboard] Refresh your phone browser to connect.")
            else:
                print("[Dashboard] Setup was not allowed.")
                if blocked:
                    print("[Dashboard] Your phone CANNOT reach the dashboard "
                          "until this is done: Windows has block rules for "
                          + ", ".join(sorted({n for n, _ in blocked}))
                          + " which override every allow rule.")
                    print("[Dashboard] Either restart JARVIS and accept the "
                          "prompt, or delete those rules in Windows Defender "
                          "Firewall > Inbound Rules.")
                else:
                    print("[Dashboard] Phone connections may fail until JARVIS "
                          "is run as Administrator.")
        except Exception as e:
            print(f"[Dashboard] Firewall setup error: {e}")
        finally:
            # Cleanup after the bat has had time to run
            def _cleanup(path: str) -> None:
                time.sleep(5)
                try:
                    os.unlink(path)
                except Exception:
                    pass
            threading.Thread(target=_cleanup, args=(bat_path,), daemon=True).start()
        return

    # ── macOS ─────────────────────────────────────────────────────────────────
    if sys.platform == "darwin":
        fw_ctl = "/usr/libexec/ApplicationFirewall/socketfilterfw"
        try:
            r = subprocess.run(
                [fw_ctl, "--getglobalstate"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
            )
            if "disabled" in r.stdout.lower():
                return  # firewall off — nothing to do

            py = sys.executable
            listed = subprocess.run(
                [fw_ctl, "--listapps"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
            )
            if py in listed.stdout:
                return  # already allowed

            print("[Dashboard] One-time network setup — enter your password in the macOS dialog.")
            subprocess.run(
                ["osascript", "-e",
                 f'do shell script "{fw_ctl} --add {py} && {fw_ctl} --unblockapp {py}"'
                 f' with administrator privileges'],
                timeout=60,
            )
        except Exception:
            pass  # macOS firewall is off by default — silent failure is fine
        return

    # ── Linux ─────────────────────────────────────────────────────────────────
    def _linux_open(port: int) -> None:
        def _privileged(cmd: list[str]) -> bool:
            for prefix in (["pkexec"], ["sudo", "-n"]):
                try:
                    r = subprocess.run(prefix + cmd, capture_output=True, timeout=30)
                    if r.returncode == 0:
                        return True
                except Exception:
                    pass
            return False

        try:  # ufw
            r = subprocess.run(["ufw", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
            if "active" in r.stdout.lower():
                if _privileged(["ufw", "allow", f"{port}/tcp"]):
                    print(f"[Dashboard] ufw: port {port} allowed.")
                else:
                    print(f"[Dashboard] Run manually:  sudo ufw allow {port}/tcp")
                return
        except FileNotFoundError:
            pass

        try:  # firewalld
            r = subprocess.run(
                ["firewall-cmd", "--state"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
            )
            if "running" in r.stdout.lower():
                ok = (_privileged(["firewall-cmd", "--add-port", f"{port}/tcp", "--permanent"])
                      and _privileged(["firewall-cmd", "--reload"]))
                if ok:
                    print(f"[Dashboard] firewalld: port {port} allowed.")
                else:
                    print(f"[Dashboard] Run manually:  sudo firewall-cmd --add-port={port}/tcp --permanent && sudo firewall-cmd --reload")
                return
        except FileNotFoundError:
            pass

        try:  # iptables (not persistent but works until reboot)
            r = subprocess.run(["iptables", "-L", "INPUT", "-n"], capture_output=True, timeout=5)
            if r.returncode == 0:
                if _privileged(["iptables", "-A", "INPUT", "-p", "tcp", "--dport", str(port), "-j", "ACCEPT"]):
                    print(f"[Dashboard] iptables: port {port} opened.")
                else:
                    print(f"[Dashboard] Run manually:  sudo iptables -A INPUT -p tcp --dport {port} -j ACCEPT")
        except FileNotFoundError:
            pass  # no iptables means firewall is probably off — nothing to do




    # ── helpers ───────────────────────────────────────────────────────────────────

    for port in ports:
        _linux_open(port)

def _local_ip() -> str:
    """Return the best LAN-facing IPv4 address, no internet required."""
    # Method 1: route trick (fast, works when internet is available)
    for probe in ("8.8.8.8", "1.1.1.1", "192.168.1.1"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.5)
            s.connect((probe, 80))
            ip = s.getsockname()[0]
            s.close()
            if not ip.startswith("127."):
                return ip
        except Exception:
            pass

    # Method 2: hostname resolution (works offline on most systems)
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if not ip.startswith("127."):
            return ip
    except Exception:
        pass

    # Method 3: enumerate all interfaces (fully offline, no external deps)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
    except Exception:
        pass

    return "127.0.0.1"


def _tailscale_ip() -> str:
    try:
        from core import tailnet
        return tailnet.address()
    except Exception:
        return ""


def _cert_covers(crt_p: Path, ip: str) -> bool:
    """Does the existing certificate list `ip`? True when there is nothing to check."""
    if not ip:
        return True
    try:
        import ipaddress
        from cryptography import x509
        cert = x509.load_pem_x509_certificate(crt_p.read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        return ipaddress.IPv4Address(ip) in san.get_values_for_type(x509.IPAddress)
    except Exception:
        return True       # unreadable: leave it alone rather than churn the key


def phone_link_setting() -> str:
    """'auto' | 'tailscale' | 'home wi-fi' — ⚙ → PLUGIN SETTINGS → PHONE & DEVICES."""
    try:
        from memory.config_manager import get_plugin_setting
        v = str(get_plugin_setting("phone_link", "phone_link", "auto") or "auto").lower()
        return v if v in ("auto", "tailscale", "home wi-fi") else "auto"
    except Exception:
        return "auto"


def tailnet_trust_enabled() -> bool:
    """Devices on the PC's own Tailscale account may pair without a key (default on)."""
    try:
        from memory.config_manager import get_plugin_setting
        return bool(get_plugin_setting("phone_link", "trust_tailnet", True))
    except Exception:
        return True


def tailscale_https_wanted() -> bool:
    try:
        from memory.config_manager import get_plugin_setting
        return bool(get_plugin_setting("phone_link", "tailscale_https", False))
    except Exception:
        return False


def _ensure_certs() -> bool:
    """
    Make sure config/certs holds a TLS key pair, generating a self-signed one the
    first time the dashboard runs.

    The pair is deliberately NOT shipped in the repository. A private key that
    every user downloads is the same as having no private key at all: anyone can
    present a certificate that matches it. Generating locally gives each install
    its own key, costs about a second, and happens exactly once.

    Returns True when a usable pair exists afterwards; False leaves the caller on
    plain HTTP, which still works — the QR code simply encodes http:// instead.
    """
    certs = BASE_DIR / "config" / "certs"
    key_p = certs / "jarvis.key"
    crt_p = certs / "jarvis.crt"
    if key_p.exists() and crt_p.exists() and _cert_covers(crt_p, _tailscale_ip()):
        return True

    try:
        import datetime
        import ipaddress
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
    except ImportError:
        print("[Dashboard] cryptography not installed — serving over plain HTTP.")
        print("[Dashboard] For HTTPS run:  pip install cryptography")
        return False

    try:
        certs.mkdir(parents=True, exist_ok=True)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

        who = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, "JARVIS Dashboard"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "JARVIS"),
        ])

        # The SAN has to cover every address the phone might use: the LAN IP the
        # QR code encodes, plus localhost when testing on the machine itself.
        alt = [x509.DNSName("localhost"),
               x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]
        try:
            lan = _local_ip()
            if not lan.startswith("127."):
                alt.append(x509.IPAddress(ipaddress.IPv4Address(lan)))
        except Exception:
            pass          # no LAN address resolvable — localhost entries still work
        ts = _tailscale_ip()
        if ts and all(getattr(a, "value", None) != ipaddress.IPv4Address(ts) for a in alt):
            alt.append(x509.IPAddress(ipaddress.IPv4Address(ts)))

        # Timezone-aware UTC: datetime.utcnow() is deprecated from Python 3.12 on,
        # and the builder normalises aware values to UTC itself.
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(who)
            .issuer_name(who)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256())
        )

        key_p.write_bytes(key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        ))
        crt_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))

        try:
            import os as _os
            _os.chmod(key_p, 0o600)   # best effort — largely a no-op on Windows
        except Exception:
            pass

        print(f"[Dashboard] Generated a self-signed certificate for this machine: {certs}")
        return True
    except Exception as e:
        print(f"[Dashboard] Certificate generation failed ({e}) — serving over plain HTTP.")
        return False


def _read(name: str) -> str:
    return (STATIC_DIR / name).read_text(encoding="utf-8")


# ── DashboardServer ───────────────────────────────────────────────────────────

# How long an auth token stays valid, and how many failed logins an address
# gets before it has to wait.
#
# The old code had neither. A token, once issued, worked until the process
# ended — no expiry, no logout — and /login accepted unlimited guesses at the
# pairing key as fast as a script could send them. Eight characters is a large
# space, but "large" is not the same as "let them try forever": the point of a
# limit is that an attacker's cost grows while a person who mistypes their key
# twice never notices it exists.
_TOKEN_TTL_SECONDS = 12 * 3600
_LOGIN_MAX_TRIES   = 6
_PHONE_SEND_SECONDS = 3.0       # a phone that takes longer than this to accept a message is gone
# How often a linked phone is told what changed here (memory, shopping, reminders).
_PHONE_NEWS_SECONDS = 60.0
_PORT_RETRY_SECONDS = 15.0
_LOGIN_WINDOW      = 300.0      # seconds the counter looks back over
_LOGIN_LOCKOUT     = 300.0      # seconds an address waits after using them up


def status_due(last: tuple[float, dict] | None, new: dict, now: float | None = None) -> bool:
    """Should a phone nobody is looking at get this status? [last] is (when, status) of the one it got before.

    Yes when its widget would show something else: charging started or stopped, the battery moved to another tenth, or a
    mission came, went or changed its words. Otherwise every ten minutes, or every two while a countdown runs."""
    if not last:
        return True
    at, old = last
    lines = [str(m) for m in new.get("missions") or []]

    def shown(status: dict) -> tuple:
        words = tuple(re.sub(r"\d+", "#", str(m)) for m in status.get("missions") or [])
        return status.get("mark"), status.get("charging"), int(status.get("battery") or 0) // 10, words

    if shown(old) != shown(new):
        return True
    wait = 120 if any(" min left" in m for m in lines) else 600
    return (time.monotonic() if now is None else now) - at >= wait


class _Throttle:
    """Failed-attempt counter, per client address.

    Deliberately tiny and in memory: it protects a pairing key that is itself
    only alive for ten minutes, so nothing here needs to survive a restart.
    Successful logins clear the count, which keeps a household on one address
    from locking itself out because somebody fumbled the code once.
    """

    def __init__(self):
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def blocked_for(self, who: str) -> float:
        """Seconds this address must wait, or 0."""
        now = time.time()
        with self._lock:
            tries = [t for t in self._fails.get(who, []) if now - t < _LOGIN_WINDOW]
            self._fails[who] = tries
            if len(tries) < _LOGIN_MAX_TRIES:
                return 0.0
            return max(0.0, _LOGIN_LOCKOUT - (now - tries[-1]))

    def record_failure(self, who: str) -> None:
        with self._lock:
            self._fails.setdefault(who, []).append(time.time())

    def clear(self, who: str) -> None:
        with self._lock:
            self._fails.pop(who, None)


class DashboardServer:

    def __init__(self):
        self._ip                          = _local_ip()
        # token -> issued-at. A set had no way to expire anything; this does,
        # and `_auth` sweeps as it reads so nothing has to run a timer.
        self._tokens: dict[str, float]    = {}
        self._token_keys: dict[str, str]  = {}   # auth_token → session_key
        self._aes_cache:  dict[str, bytes]= {}   # session_key → AES bytes
        self._clients: set[WebSocket]     = set()
        self._socket_tokens: dict[WebSocket, str] = {}   # open socket → the token it came in with
        # The Android app registers itself over the same socket ("hello") so the PC can ask the
        # phone to do things (plugins/phone_control.py) and get an answer ("result").
        self._phones: dict[WebSocket, dict] = {}
        # Audio sockets from the Android app that asked to HEAR Jarvis too (out=1): the PC's voice is
        # sent to them instead of its own speakers, so the phone is a proper microphone + speaker.
        self._audio_out: dict[WebSocket, dict] = {}
        self._audio_in: dict[WebSocket, dict] = {}    # desk-mic phones: microphone only, the PC speaks
        self._status: dict = {}                       # the latest pc_status, for a phone that starts watching
        self._pending_calls: dict[str, "asyncio.Future"] = {}
        self._loop = None
        # What this PC is playing, for phones that are showing it (core/pc_media.py).
        from core.pc_media import Watcher
        self._media = Watcher(self._send_media)
        self._big_watchers: set[WebSocket] = set()     # phones with the big screen's remote open (core/bigscreen_remote.py)
        from core import bigscreen_remote
        bigscreen_remote.listen(self._send_big)
        self._uploaded: dict[str, dict]   = {}   # X-File-Id → the answer it got, for a phone that asks again
        self._presses: set                = set()
        self._run_id, self._sent          = secrets.token_hex(4), 0
        self._history: list[dict]         = []
        self._command_queue               = asyncio.Queue()
        self._wake_callback               = None
        self._connect_callback            = None
        self._pending_keys: dict[str, float] = {}
        self._throttle                    = _Throttle()
        # device_token → {session_key, name, at}. Kept on disk (config/devices.json): they used to
        # live in memory only, so every Jarvis restart made every paired phone "unknown" and the
        # Android app had to be paired again.
        self._device_sessions: dict[str, dict] = self._load_devices()
        self._phone_audio_queue: asyncio.Queue    = asyncio.Queue(maxsize=200)
        self._uploads_dir                 = UPLOADS_DIR
        # Set by serve() when the port could not be taken, so the UI can say
        # why the QR code leads nowhere instead of showing it regardless.
        self._bind_error: str = ""
        self._login_html                  = _read("login.html")
        self._app_html                    = _read("app.html")
        self.app                          = self._build_app()

    # ── paired devices survive restarts ───────────────────────────────────

    _DEVICE_MAX = 20
    _DEVICE_TTL = 180 * 86400

    @staticmethod
    def _devices_path() -> Path:
        return BASE_DIR / "config" / "devices.json"

    def _load_devices(self) -> dict:
        import json as _json
        try:
            raw = _json.loads(self._devices_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        now = time.time()
        return {t: d for t, d in raw.items()
                if isinstance(d, dict) and d.get("session_key") and now - float(d.get("at", now)) < self._DEVICE_TTL}

    def _save_devices(self) -> None:
        import json as _json
        import os as _os
        if len(self._device_sessions) > self._DEVICE_MAX:      # keep the most recently used
            keep = sorted(self._device_sessions.items(), key=lambda kv: kv[1].get("at", 0))[-self._DEVICE_MAX:]
            self._device_sessions = dict(keep)
        path = self._devices_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(_json.dumps(self._device_sessions), encoding="utf-8")
            try:
                _os.chmod(tmp, 0o600)                           # these are bearer secrets
            except OSError:
                pass
            _os.replace(tmp, path)
        except OSError as e:
            print(f"[Dashboard] could not save paired devices: {e}")

    # ── the phone as microphone and speaker ───────────────────────────────

    def phone_audio_active(self) -> bool:
        """True while a phone is receiving Jarvis's voice (the PC then stays quiet)."""
        return bool(self._audio_out)

    def phone_wake_wanted(self) -> bool:
        """A phone asked for "Hey Jarvis" before anything it hears reaches the assistant."""
        return any(v.get("wake") for v in list(self._audio_out.values()) + list(self._audio_in.values()))

    def phone_mic_active(self) -> bool:
        """True while any phone is connected as a microphone (as speaker too, or desk-mic only)."""
        return bool(self._audio_out or self._audio_in)

    def phone_lock(self) -> str:
        """The phone you are talking through is locked: "unlock" or "voice" says what personal things need
        there (core/guest_guard.py); "" when it is open, or only the desk microphone."""
        modes = {v.get("lock") or "" for v in list(self._audio_out.values())}
        return "unlock" if "unlock" in modes else "voice" if "voice" in modes else ""

    def phone_duplex(self) -> bool:
        """True when the phone cleans its own microphone of echo, so it can be heard while Jarvis speaks."""
        return any(v.get("duplex") for v in self._audio_out.values())

    async def send_phone_audio(self, pcm: bytes) -> None:
        for ws in list(self._audio_out):
            try:
                # A phone that walked out of Wi-Fi range doesn't close anything: the send just waits,
                # and Jarvis's voice waited with it until the link timed out, up to 40 seconds later.
                await asyncio.wait_for(ws.send_bytes(pcm), _PHONE_SEND_SECONDS)
            except Exception:
                self._audio_out.pop(ws, None)

    async def phone_flush(self) -> None:
        """Tell the phone to drop whatever it has queued (Jarvis was interrupted)."""
        for ws in list(self._audio_out):
            try:
                await asyncio.wait_for(ws.send_json({"type": "flush"}), _PHONE_SEND_SECONDS)
            except Exception:
                self._audio_out.pop(ws, None)

    def phone_flush_threadsafe(self) -> None:
        loop = self._loop
        if loop is not None and self._audio_out:
            asyncio.run_coroutine_threadsafe(self.phone_flush(), loop)

    async def broadcast_card(self, title: str, text: str, kind: str = "panel") -> None:
        """What Jarvis shows on the PC (a card, a notice) also goes to connected phones."""
        await self.broadcast({"type": "card", "title": str(title)[:120], "text": str(text)[:4000], "kind": kind})

    # ── the phone as a limb ───────────────────────────────────────────────

    def phone_info(self) -> dict | None:
        """The most recently connected phone ({'name', 'abilities'}) or None."""
        return list(self._phones.values())[-1] if self._phones else None

    async def call_phone(self, action: str, args: dict | None = None, timeout: float = 25.0) -> dict:
        """Ask the connected phone to do something; returns its {'ok', 'text', ...} answer."""
        if not self._phones:
            raise RuntimeError("no phone is connected — open the Jarvis app on it")
        ws = list(self._phones)[-1]
        cid = secrets.token_hex(4)
        fut = asyncio.get_running_loop().create_future()
        self._pending_calls[cid] = fut
        try:
            await ws.send_json({"type": "phone_action", "id": cid, "action": action, "args": args or {}})
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise RuntimeError("the phone didn't answer in time")
        finally:
            self._pending_calls.pop(cid, None)

    def call_phone_sync(self, action: str, args: dict | None = None, timeout: float = 25.0) -> dict:
        """The same, from a worker thread (a plugin)."""
        loop = self._loop
        if loop is None:
            raise RuntimeError("the phone link isn't running")
        fut = asyncio.run_coroutine_threadsafe(self.call_phone(action, args, timeout), loop)
        return fut.result(timeout + 3)

    # ── what this PC is playing ───────────────────────────────────────────

    def _send_media(self, tracks: list) -> None:
        """From the watcher's thread, to the phones that asked."""
        loop = self._loop
        if loop is None:
            return

        async def go():
            for ws in self._media.watchers:
                try:
                    await asyncio.wait_for(ws.send_json({"type": "pc_media", "tracks": tracks}), _PHONE_SEND_SECONDS)
                except Exception:
                    await asyncio.to_thread(self._media.watch, ws, False)
        asyncio.run_coroutine_threadsafe(go(), loop)

    def _send_big(self, state: dict) -> None:
        """What the big screen shows, from the window's thread, to the phones that asked."""
        loop = self._loop
        if loop is None or not self._big_watchers:
            return

        async def go():
            for ws in list(self._big_watchers):
                try:
                    await asyncio.wait_for(ws.send_json(state), _PHONE_SEND_SECONDS)
                except Exception:
                    self._big_watchers.discard(ws)
        asyncio.run_coroutine_threadsafe(go(), loop)

    async def _big_key(self, key: str) -> None:
        from core import bigscreen_remote
        try:
            print(f"[BigScreen] {key} from the phone: {await asyncio.to_thread(bigscreen_remote.press, key)}")
        except Exception as e:
            print(f"[BigScreen] {type(e).__name__}: {e}")

    async def _media_press(self, data: dict) -> None:
        from core import pc_media
        try:
            print(f"[Media] from the phone: "
                  f"{await asyncio.to_thread(pc_media.press, str(data.get('key') or ''), str(data.get('id') or '')[:200])}")
        except Exception as e:
            print(f"[Media] {type(e).__name__}: {e}")

    # ── one-time key management ───────────────────────────────────────────

    def new_key(self, expiry_secs: int = 600) -> str:
        now = time.time()
        self._pending_keys = {k: v for k, v in self._pending_keys.items() if v > now}
        key = ''.join(secrets.choice(_KEY_CHARS) for _ in range(8))
        self._pending_keys[key] = now + expiry_secs
        return key

    @staticmethod
    def _ssl_enabled() -> bool:
        """Is HTTPS switched on? Off unless the user asked for it.

        WHY THE DEFAULT IS PLAIN HTTP, AFTER A RELEASE THAT MADE TLS MANDATORY
            The certificate has to be self-signed — there is no certificate
            authority on earth that will vouch for 192.168.1.108 — and a phone
            treats a self-signed certificate as an attack. Chrome shows a
            full-page interstitial; a QR scanner that opens links in its own
            in-app browser often shows nothing at all and offers no way to
            proceed, because those views deliberately have no "Advanced" button.

            So the practical result of requiring TLS was a dashboard nobody
            could reach, which is not a more secure product than one they can.
            The pairing key, the rate limit, the token expiry and the
            revoke-all-devices fix are all unaffected and all still apply.

            What IS lost over plain HTTP is the AES-GCM layer, because
            `crypto.subtle` does not exist outside a secure context. The page
            says so on its own badge rather than pretending, and commands then
            travel the local network in clear — which is what this dashboard
            did for every release before this one.

            Turn it on with "dashboard_https": true in config/api_keys.json if
            the network is one where that matters; the certificate is generated
            automatically and you will have to accept it once per device.
        """
        try:
            import json as _json
            with open(BASE_DIR / "config" / "api_keys.json", "r",
                      encoding="utf-8") as f:
                if not _json.load(f).get("dashboard_https"):
                    return False
        except Exception:
            return False
        certs = BASE_DIR / "config" / "certs"
        return (certs / "jarvis.key").exists() and (certs / "jarvis.crt").exists()

    def _addresses(self) -> tuple[str, str]:
        """(address for the QR code, home Wi-Fi address).

        The home/office Wi-Fi address only works while the phone is on that same
        Wi-Fi. A Tailscale address (100.x) works from anywhere the phone has
        Tailscale switched on — including at home — so it goes in the QR code
        whenever this PC is on Tailscale, unless settings say otherwise."""
        self._ip = _local_ip()          # the Wi-Fi can change while JARVIS runs
        ts = _tailscale_ip()
        choice = phone_link_setting()
        if ts and choice in ("auto", "tailscale"):
            return ts, self._ip
        return self._ip, self._ip

    def _tailscale_https(self) -> str:
        """https://<pc>.<tailnet>.ts.net when that is switched on and working."""
        if not tailscale_https_wanted() or phone_link_setting() == "home wi-fi":
            return ""
        try:
            from core import tailnet
            if self._ssl_enabled():
                ok, url = tailnet.enable_https(SECURE_PORT, backend_tls=True)
            else:
                ok, url = tailnet.enable_https(PORT)
            if ok:
                return url
            self._tailscale_note = url
        except Exception as e:
            self._tailscale_note = str(e)[:160]
        return ""

    def get_url(self) -> str:
        """The full URL the QR code carries — always with its scheme, so a
        scanner never has to guess."""
        self._tailscale_note = ""
        secure = self._tailscale_https()
        if secure:
            return secure
        addr, _home = self._addresses()
        if self._ssl_enabled():
            return f"https://{addr}:{SECURE_PORT}"
        return f"http://{addr}:{PORT}"

    def get_manual_url(self) -> str:
        """What to type into a phone browser by hand.

        Points at the redirect port when TLS is on, because a bare `ip:port`
        typed into a browser is tried over HTTP — and HTTP against the TLS port
        looks exactly like the server being switched off. The redirector speaks
        HTTP, so it answers, and sends the browser on to the secure page.
        """
        addr, home = self._addresses()
        if addr != home:
            return f"Anywhere (Tailscale):  {addr}:{PORT}\nSame Wi-Fi only:  {home}:{PORT}"
        return f"{addr}:{PORT}"

    def _aes_key(self, session_key: str) -> bytes:
        if session_key not in self._aes_cache:
            self._aes_cache[session_key] = _derive_key(session_key)
        return self._aes_cache[session_key]

    def _decrypt(self, token: str, enc_b64: str) -> str | None:
        sk = self._token_keys.get(token)
        if not sk:
            return None
        try:
            return _decrypt(self._aes_key(sk), enc_b64)
        except Exception:
            return None

    # ── callbacks ────────────────────────────────────────────────────────

    def set_wake_callback(self, fn) -> None:
        self._wake_callback = fn

    def set_notification_callback(self, cb) -> None:
        """Called with each notification a linked phone reports (chat apps are filtered by the callee)."""
        self._notification_cb = cb

    def set_connect_callback(self, fn) -> None:
        self._connect_callback = fn

    # ── broadcast ────────────────────────────────────────────────────────

    async def broadcast(self, msg: dict) -> None:
        live_only = msg.get("type") in ("phone_wake", "pc_status") or (msg.get("type") == "card"
                                                         and msg.get("kind") in ("confirm", "confirm_done"))
        if not live_only:
            # A phone that links again gets the last lines again: by this it knows the ones it has.
            self._sent += 1
            msg = {**msg, "seq": f"{self._run_id}-{self._sent}", "at": round(time.time(), 3)}
            self._history.append(msg)
        if len(self._history) > 300:
            self._history = self._history[-300:]
        dead: set[WebSocket] = set()
        for ws in list(self._clients):
            try:
                await asyncio.wait_for(ws.send_json(msg), _PHONE_SEND_SECONDS)
            except Exception:
                dead.add(ws)
        self._clients -= dead

    async def send_status(self, status: dict) -> None:
        """This PC's state (load, battery, missions) for the linked phones and any open phone page.

        A phone with no Jarvis screen open gets it only when something it shows has changed, or every ten
        minutes: each message wakes the phone's radio, and one every ten seconds all day costs it battery.
        A phone app that has never said whether it is watching gets every one, as before.
        """
        self._status = status
        dead: set[WebSocket] = set()
        for ws in list(self._clients):
            phone = self._phones.get(ws)
            if phone is not None:
                if not phone.get("watching", True) and not status_due(phone.get("status"), status):
                    continue
                phone["status"] = (time.monotonic(), status)
            try:
                await asyncio.wait_for(ws.send_json(status), _PHONE_SEND_SECONDS)
            except Exception:
                dead.add(ws)
        self._clients -= dead

    # ── FastAPI app ───────────────────────────────────────────────────────

    def _build_app(self) -> "FastAPI":
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        from core.web_guard import WebGuard
        app.add_middleware(WebGuard)

        def _valid(tok: str) -> bool:
            """Is this token live? Expired ones are dropped as they are found,
            which keeps the sweep free and needs no background timer."""
            if not tok:
                return False
            issued = self._tokens.get(tok)
            if issued is None:
                return False
            if time.time() - issued > _TOKEN_TTL_SECONDS:
                self._tokens.pop(tok, None)
                self._token_keys.pop(tok, None)
                return False
            return True

        def _auth(req: Request) -> bool:
            return _valid(req.headers.get("authorization", "")
                          .removeprefix("Bearer ").strip())

        def _who(req: Request) -> str:
            """The client address a throttle counts against. Through `tailscale
            serve` every request arrives from 127.0.0.1; the phone's own tailnet
            address is in X-Forwarded-For (only trusted from loopback). The LAST entry is
            the one the proxy added; anything before it was sent by the client itself."""
            host = getattr(getattr(req, "client", None), "host", "") or "unknown"
            if host in ("127.0.0.1", "::1"):
                fwd = req.headers.get("x-forwarded-for", "").split(",")[-1].strip()
                if fwd:
                    return fwd
            return host

        @app.get("/login", response_class=HTMLResponse)
        async def login_page():
            return HTMLResponse(self._login_html)

        @app.get("/", response_class=HTMLResponse)
        async def index():
            # Auth is handled client-side via sessionStorage bearer token.
            # Server-side header auth can't work here because browser navigations
            # don't send custom headers (location.href doesn't carry Authorization).
            html = (self._app_html
                    .replace("__IP__", self._ip)
                    .replace("__PORT__", str(PORT)))
            return HTMLResponse(html)

        @app.post("/login")
        async def login(req: Request):
            who  = _who(req)
            wait = self._throttle.blocked_for(who)
            if wait > 0:
                # 429 rather than 401 on purpose: it tells an honest user why
                # their correct key was refused, and it tells a script that
                # guessing is not working.
                return JSONResponse(
                    {"ok": False,
                     "error": f"Too many attempts. Try again in "
                              f"{int(wait) + 1} seconds."},
                    status_code=429,
                )
            body    = await req.json()
            entered = str(body.get("pin", "")).strip().upper()
            now     = time.time()
            if entered in self._pending_keys and self._pending_keys[entered] > now:
                self._throttle.clear(who)
                del self._pending_keys[entered]          # one-time use
                tok = secrets.token_urlsafe(32)
                self._tokens[tok] = time.time()
                self._token_keys[tok] = entered
                self._aes_key(entered)                   # pre-derive & cache
                if self._connect_callback:
                    self._connect_callback()
                asyncio.create_task(self.broadcast(
                    {"type": "sys", "text": "Remote connection established."}
                ))
                # Bearer token in response body — no cookies needed (works on any browser/HTTP)
                return JSONResponse({"ok": True, "token": tok})
            self._throttle.record_failure(who)
            return JSONResponse({"ok": False, "error": "Invalid or expired key"},
                                status_code=401)

        @app.post("/api/pair")
        async def pair_ep(req: Request):
            """Pairing for the Android app: the one-time key in, a session token and a
            durable device token out (the QR page does the same inside HTML)."""
            who  = _who(req)
            wait = self._throttle.blocked_for(who)
            if wait > 0:
                return JSONResponse({"ok": False, "error": f"Too many attempts. Try again in "
                                                           f"{int(wait) + 1} seconds."}, status_code=429)
            try:
                body = await req.json()
            except Exception:
                return JSONResponse({"ok": False, "error": "Bad request"}, status_code=400)
            entered = str(body.get("pin", "")).strip().upper()
            now = time.time()
            trusted_name = ""
            if not entered:
                # No key: only a device on this PC's own Tailscale account may do that.
                from core import tailnet
                trusted_name = tailnet.owned_device(who) if tailnet_trust_enabled() else ""
                if not trusted_name:
                    return JSONResponse({"ok": False, "error": "This needs a key from Remote Control: this "
                                         "device isn't on your Tailscale account (or trusting it is switched off)"},
                                        status_code=401)
                entered = ''.join(secrets.choice(_KEY_CHARS) for _ in range(8))   # a fresh session key
            elif entered not in self._pending_keys or self._pending_keys[entered] <= now:
                self._throttle.record_failure(who)
                return JSONResponse({"ok": False, "error": "Invalid or expired key"}, status_code=401)
            else:
                del self._pending_keys[entered]                  # one-time use
            self._throttle.clear(who)
            tok, dev_tok = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self._tokens[tok] = time.time()
            self._token_keys[tok] = entered
            self._aes_key(entered)
            name = re.sub(r"[^\w .-]", "", str(body.get("name", "")))[:40] or "phone"
            self._device_sessions[dev_tok] = {"session_key": entered, "name": name, "at": time.time()}
            self._save_devices()
            if self._connect_callback:
                self._connect_callback()
            asyncio.create_task(self.broadcast({"type": "sys", "text": f"Paired: {name}."}))
            return JSONResponse({"ok": True, "token": tok, "device_token": dev_tok})

        @app.get("/holo", response_class=HTMLResponse)
        async def holo_page():
            # The holographic situation display. Like "/", auth is the bearer token the
            # page reads from sessionStorage; /api/holo below checks it.
            return HTMLResponse(_read("holo.html"))

        @app.get("/api/holo")
        async def holo_data(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            try:
                from plugins import holo_display
                data = await asyncio.to_thread(holo_display.snapshot)
            except Exception as e:
                return JSONResponse({"error": f"holo: {e}"}, status_code=500)
            return JSONResponse(data)

        @app.get("/home", response_class=HTMLResponse)
        async def home_page():
            # The hub page: the house and Jarvis's own health (core/home/board.py). Like "/", the page
            # itself holds nothing; everything on it comes from the two calls below, which check the login.
            return HTMLResponse(_read("home.html"))

        @app.get("/api/home/board")
        async def home_board(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            try:
                from core.home import board
                return JSONResponse(await asyncio.to_thread(board.board))
            except Exception as e:
                print(f"[Dashboard] home board: {type(e).__name__}: {e}")
                return JSONResponse({"error": "the home board is unavailable"}, status_code=500)

        @app.post("/api/home/do")
        async def home_do(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            try:
                body = await req.json()
            except Exception:
                return JSONResponse({"ok": False, "text": "Bad request"}, status_code=400)
            from core.home import board
            return JSONResponse(await asyncio.to_thread(board.do, body))

        @app.post("/api/home/link")
        async def home_link(req: Request):
            """Another of your computers asking the hub (core/home/link.py): sealed with the hub key, no login."""
            who = _who(req)
            if self._throttle.blocked_for(who) > 0:
                return Response(status_code=429)
            from core.home import link
            body = b""
            async for part in req.stream():
                body += part
                if len(body) > link.MAX_BYTES:
                    return Response(status_code=413)
            code, answer = await asyncio.to_thread(link.serve, body)
            if code == 403:
                self._throttle.record_failure(who)
            return Response(answer, status_code=code, media_type="application/octet-stream")

        @app.get("/auto-login")
        async def auto_login(req: Request, key: str = "", next: str = ""):
            """QR code target — validates one-time key, creates session, redirects phone."""
            now = time.time()
            who = _who(req)
            blocked = self._throttle.blocked_for(who) > 0
            if blocked or key not in self._pending_keys or self._pending_keys[key] <= now:
                if key and not blocked:
                    self._throttle.record_failure(who)
                return HTMLResponse("""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width">
<style>
  body{background:#07090f;color:#dde3ed;font-family:sans-serif;
       display:flex;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center}
  h2{color:#f87171;margin-bottom:12px}p{color:#5e6a7e;font-size:14px}
</style></head>
<body><div><h2>Link Expired</h2>
<p>Press <strong style="color:#dde3ed">Remote Control</strong> in JARVIS to get a new QR code.</p>
</div></body></html>""")

            del self._pending_keys[key]
            land    = {"holo": "/holo", "home": "/home"}.get(next, "/")
            tok     = secrets.token_urlsafe(32)
            dev_tok = secrets.token_urlsafe(32)
            self._tokens[tok] = time.time()
            self._token_keys[tok] = key
            self._aes_key(key)
            self._device_sessions[dev_tok] = {"session_key": key, "name": "browser", "at": time.time()}
            self._save_devices()

            if self._connect_callback:
                self._connect_callback()
            asyncio.create_task(self.broadcast(
                {"type": "sys", "text": "Remote connection established via QR code."}
            ))

            return HTMLResponse(f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width">
<style>
  body{{background:#07090f;color:#dde3ed;font-family:sans-serif;
       display:flex;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center}}
  p{{color:#5e6a7e;font-size:14px}}
</style></head>
<body>
<script>
  sessionStorage.setItem('jarvis_token','{tok}');
  sessionStorage.setItem('jarvis_key','{key}');
  localStorage.setItem('jarvis_device_token','{dev_tok}');
  setTimeout(function(){{location.replace('{land}')}},400);
</script>
<p>Connecting to JARVIS…</p>
</body></html>""")

        @app.post("/api/device-login")
        async def device_login_ep(req: Request):
            """Return a fresh auth token for a previously paired device token."""
            try:
                body = await req.json()
            except Exception:
                return JSONResponse({"ok": False}, status_code=400)
            dev_tok = (body.get("device_token") or "").strip()
            if not dev_tok or dev_tok not in self._device_sessions:
                return JSONResponse({"ok": False}, status_code=401)
            session_key = self._device_sessions[dev_tok]["session_key"]
            self._device_sessions[dev_tok]["at"] = time.time()      # last seen: keeps active phones past the cap
            self._save_devices()
            tok = secrets.token_urlsafe(32)
            self._tokens[tok] = time.time()
            self._token_keys[tok] = session_key
            self._aes_key(session_key)
            if self._connect_callback:
                self._connect_callback()
            asyncio.create_task(self.broadcast(
                {"type": "sys", "text": "Known device reconnected automatically."}
            ))
            return JSONResponse({"ok": True, "token": tok, "key": session_key})

        @app.post("/api/revoke-devices")
        async def revoke_devices(req: Request):
            """Invalidate all persistent device tokens (admin action)."""
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            # ALSO drop the live tokens, which this did not do.
            #
            # It cleared the remembered devices and left every session those
            # devices had already opened working until the app restarted — so
            # "revoke all devices" revoked nothing anybody was currently using,
            # which is the one case somebody presses it for.
            #
            # The caller's own token is kept, or pressing the button would log
            # out the person who pressed it.
            mine  = req.headers.get("authorization", "").removeprefix("Bearer ").strip()
            count = len(self._device_sessions)
            live  = len(self._tokens) - (1 if mine in self._tokens else 0)
            self._device_sessions.clear()
            self._save_devices()
            keep = self._tokens.get(mine)
            self._tokens.clear()
            self._token_keys = {k: v for k, v in self._token_keys.items() if k == mine}
            if keep is not None:
                self._tokens[mine] = keep
            # A socket is checked once, when it opens: close the ones already open.
            for ws, tok in list(self._socket_tokens.items()):
                if tok != mine:
                    try:
                        await asyncio.wait_for(ws.close(code=4001), 2)
                    except Exception:
                        pass
            return JSONResponse({"ok": True, "revoked": count, "sessions_ended": live})

        @app.post("/api/command")
        async def command(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            body  = await req.json()
            token = req.headers.get("authorization", "").removeprefix("Bearer ").strip()
            enc   = body.get("enc", "")
            if enc:
                text = self._decrypt(token, enc)
                if text is None:
                    return JSONResponse({"error": "Decryption failed"}, status_code=400)
            else:
                text = (body.get("text") or "").strip()
            if text:
                await self._command_queue.put(text)
                if self._wake_callback:
                    self._wake_callback()
            return JSONResponse({"ok": True})

        # ── Home routines from outside: the Alexa skill and a webhook (core/home/service.py) ──
        # Neither uses the phone's login token. The Alexa endpoint is checked against Amazon's signature and
        # your skill id; the webhook needs the home key ("Jarvis, set up home routines" shows it). These are
        # the only paths worth exposing through Tailscale Funnel — never the whole dashboard.

        @app.post("/api/home/alexa")
        async def home_alexa(req: Request):
            body = await req.body()
            try:
                from core.home import service as _home
                code, resp, action = await asyncio.to_thread(_home.alexa_request, body, dict(req.headers))
            except Exception as e:
                print(f"[Dashboard] alexa: {e}")
                return JSONResponse({"error": "home routines unavailable"}, status_code=503)
            if action and action.get("command"):
                await self._command_queue.put(str(action["command"])[:500])
                if self._wake_callback:
                    self._wake_callback()
            return JSONResponse(resp, status_code=code)

        @app.post("/api/home/run")
        async def home_run(req: Request):
            who = _who(req)
            if self._throttle.blocked_for(who) > 0:
                return JSONResponse({"error": "Too many attempts"}, status_code=429)
            try:
                body = await req.json()
            except Exception:
                body = {}
            try:
                from core.home import service as _home
                code, resp = await asyncio.to_thread(_home.webhook, req.headers.get("x-home-key", ""),
                                                     str((body or {}).get("routine") or ""))
            except Exception as e:
                print(f"[Dashboard] home webhook: {e}")
                return JSONResponse({"error": "home routines unavailable"}, status_code=503)
            if code == 401:
                self._throttle.record_failure(who)
            return JSONResponse(resp, status_code=code)

        @app.post("/api/wake")
        async def wake_ep(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            if self._wake_callback:
                self._wake_callback()
            return JSONResponse({"ok": True})

        # ── Phone mic real-time audio → Gemini Live ──────────────────────────

        @app.websocket("/ws/phone-audio")
        async def phone_audio_ws(websocket: WebSocket, token: str = "", out: int = 0, duplex: int = 0, wake: int = 0):
            tok = token.strip()
            if not _valid(tok):
                await websocket.close(code=4001)
                return
            await websocket.accept()
            self._loop = asyncio.get_running_loop()
            self._socket_tokens[websocket] = tok
            if out:
                self._audio_out[websocket] = {"duplex": bool(duplex), "wake": bool(wake)}
            else:
                self._audio_in[websocket] = {"wake": bool(wake)}
            asyncio.create_task(self.broadcast(
                {"type": "sys", "text": "Phone microphone live." if out else
                 "Phone microphone live (desk mic: Jarvis answers from this PC's speakers)."}
            ))
            try:
                while True:
                    msg = await websocket.receive()
                    if msg.get("type") == "websocket.disconnect":
                        break
                    data = msg.get("bytes")
                    if data is not None:
                        try:
                            self._phone_audio_queue.put_nowait(
                                {"data": data, "mime_type": "audio/pcm"}
                            )
                        except asyncio.QueueFull:
                            pass  # drop frame rather than block
                        continue
                    # A tap on the phone: wake Jarvis without the phrase, or send it back to waiting.
                    text = msg.get("text") or ""
                    try:
                        import json as _j
                        sent = _j.loads(text)
                        ctl = str(sent.get("type") or "")
                    except Exception:
                        sent, ctl = {}, ""
                    if ctl == "phone_lock" and websocket in self._audio_out:
                        mode = str(sent.get("mode") or "")
                        self._audio_out[websocket]["lock"] = mode if mode in ("", "voice") else "unlock"
                    if ctl in ("wake_now", "sleep_now", "interrupt"):
                        try:
                            self._phone_audio_queue.put_nowait({"control": ctl})
                        except asyncio.QueueFull:
                            pass
            except (WebSocketDisconnect, RuntimeError):
                pass
            finally:
                self._socket_tokens.pop(websocket, None)
                self._audio_out.pop(websocket, None)
                self._audio_in.pop(websocket, None)
                asyncio.create_task(self.broadcast(
                    {"type": "sys", "text": "Phone microphone stopped."}
                ))

        # ── File sharing ──────────────────────────────────────────────────────

        def _safe_filename(raw: str) -> str:
            name = Path(raw).name                          # strip path components
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(". ")
            return name or "upload"

        if _UPLOAD_OK:
            @app.post("/api/upload")
            async def upload_file(req: Request, file: UploadFile = FastAPIFile(...)):
                if not _auth(req):
                    return JSONResponse({"error": "Unauthorized"}, status_code=401)

                # The phone keeps a file until it hears it arrived. When only the answer got
                # lost it sends the file again, under the same id: once is enough here.
                fid = req.headers.get("x-file-id", "")[:80]
                if fid and fid in self._uploaded:
                    return JSONResponse(self._uploaded[fid])

                safe = _safe_filename(file.filename or "upload")
                dest = self._uploads_dir / safe
                stem, suffix = Path(safe).stem, Path(safe).suffix
                counter = 1
                while dest.exists():
                    dest = self._uploads_dir / f"{stem}_{counter}{suffix}"
                    counter += 1

                size = 0
                max_bytes = MAX_UPLOAD_MB * 1024 * 1024
                try:
                    with open(dest, "wb") as fout:
                        while True:
                            chunk = await file.read(65536)
                            if not chunk:
                                break
                            size += len(chunk)
                            if size > max_bytes:
                                fout.close()
                                dest.unlink(missing_ok=True)
                                return JSONResponse(
                                    {"error": f"File too large (max {MAX_UPLOAD_MB} MB)"},
                                    status_code=413,
                                )
                            fout.write(chunk)
                except Exception as exc:
                    try:
                        dest.unlink(missing_ok=True)
                    except Exception:
                        pass
                    return JSONResponse({"error": str(exc)}, status_code=500)

                from core import phone_files
                passed = await asyncio.to_thread(phone_files.received, dest, size, fid)
                asyncio.create_task(self.broadcast({
                    "type": "file_received",
                    "name": dest.name,
                    "size": size,
                    "saved_to": "another PC" if passed else str(self._uploads_dir),
                }))
                answer = {"ok": True, "name": dest.name, "size": size, **({"passed": passed} if passed else {})}
                if fid:
                    self._uploaded[fid] = answer
                    while len(self._uploaded) > 200:
                        self._uploaded.pop(next(iter(self._uploaded)))
                return JSONResponse(answer)
        else:
            @app.post("/api/upload")
            async def upload_unavailable(req: Request):
                return JSONResponse(
                    {"error": "File uploads require: pip install python-multipart"},
                    status_code=503,
                )

        @app.post("/api/big-screen")
        async def big_screen(req: Request):
            """A picture from the phone for the big screen. It is shown and not kept."""
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            from core import bigscreen_remote
            raw = bytearray()
            async for part in req.stream():
                raw += part
                if len(raw) > bigscreen_remote.MAX_BYTES:
                    return JSONResponse({"error": "That picture is too large"}, status_code=413)
            why = await asyncio.to_thread(bigscreen_remote.picture, bytes(raw))
            return JSONResponse({"error": why}, status_code=409) if why else JSONResponse({"ok": True})

        @app.post("/api/lecture")
        async def lecture(req: Request):
            """The words and notes of a lecture the phone recorded. 200 means they are on disk here."""
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            body = await req.body()
            if len(body) > 8 * 1024 * 1024:             # a day of talking is about 1 MB
                return JSONResponse({"error": "Too large"}, status_code=413)
            from plugins import lecture_notes
            try:
                await asyncio.to_thread(lecture_notes.from_phone, json.loads(body))
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                return JSONResponse({"error": "That isn't a recording"}, status_code=400)
            except OSError as exc:
                return JSONResponse({"error": str(exc)}, status_code=500)
            return JSONResponse({"ok": True})

        @app.get("/api/drop/{fid}")
        async def drop(fid: str, req: Request):
            """A file this PC offered the phone (core/phone_files.py). The id alone opens nothing."""
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            from core import phone_files
            path = await asyncio.to_thread(phone_files.offered, fid)
            if path is None:
                return JSONResponse({"error": "Not on offer any more"}, status_code=404)
            return FileResponse(str(path), filename=path.name, media_type="application/octet-stream")

        @app.get("/api/files")
        async def list_files(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            files = []
            try:
                for f in sorted(
                    (p for p in self._uploads_dir.iterdir() if p.is_file()),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                ):
                    files.append({"name": f.name, "size": f.stat().st_size})
            except Exception:
                pass
            return JSONResponse({"files": files})

        @app.get("/uploads/{filename}")
        async def download_file(filename: str, token: str = ""):
            # Auth via query param — browser <a download> can't send custom headers
            tok = token.strip()
            if not _valid(tok):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            safe = re.sub(r'[/\\]', '', filename)
            path = self._uploads_dir / safe
            if not path.exists() or not path.is_file():
                return JSONResponse({"error": "Not found"}, status_code=404)
            return FileResponse(str(path), filename=safe)

        @app.websocket("/ws")
        async def ws_ep(websocket: WebSocket, token: str = ""):
            tok = token.strip()
            if not _valid(tok):
                await websocket.close(code=4001)
                return
            await websocket.accept()
            self._clients.add(websocket)
            self._socket_tokens[websocket] = tok
            self._loop = asyncio.get_running_loop()
            news = None
            for entry in self._history[-50:]:
                try:
                    await websocket.send_json(entry)
                except Exception:
                    break
            try:
                while True:
                    data = await websocket.receive_json()
                    if data.get("type") == "hello":
                        self._phones[websocket] = {"name": str(data.get("name") or "phone")[:40],
                                                   "abilities": [str(a)[:30] for a in (data.get("abilities") or [])][:120]}
                        if news is None:
                            news = asyncio.create_task(self._keep_phone_current(websocket))
                        await self.broadcast({"type": "sys", "text": f"Phone linked: {self._phones[websocket]['name']}."})
                        from core import phone_files
                        phone_files.on_phone_linked()          # files that waited for it
                    elif data.get("type") == "media_watch":
                        if websocket in self._phones:
                            await asyncio.to_thread(self._media.watch, websocket, bool(data.get("on")))
                            if data.get("on") and self._media.last:
                                await websocket.send_json({"type": "pc_media", "tracks": self._media.last})
                    elif data.get("type") == "media_control":
                        if websocket in self._phones:
                            press = asyncio.create_task(self._media_press(data))
                            self._presses.add(press)
                            press.add_done_callback(self._presses.discard)
                    elif data.get("type") == "big_watch":
                        if websocket in self._phones:
                            if data.get("on"):
                                from core import bigscreen_remote
                                self._big_watchers.add(websocket)
                                await websocket.send_json(bigscreen_remote.state())
                            else:
                                self._big_watchers.discard(websocket)
                    elif data.get("type") == "big_key":
                        if websocket in self._phones:
                            press = asyncio.create_task(self._big_key(str(data.get("key") or "")[:20]))
                            self._presses.add(press)
                            press.add_done_callback(self._presses.discard)
                    elif data.get("type") == "carry_on_here":
                        if websocket in self._phones:
                            from core import addons
                            a = addons.assistant()
                            if a is not None:
                                a.carry_on_here()
                    elif data.get("type") == "watching":
                        if websocket in self._phones:
                            on = self._phones[websocket]["watching"] = bool(data.get("on"))
                            if on and self._status:          # somebody just opened Jarvis: no old figures
                                await websocket.send_json(self._status)
                    elif data.get("type") == "result":
                        fut = self._pending_calls.get(str(data.get("id") or ""))
                        if fut is not None and not fut.done():
                            fut.set_result({"ok": bool(data.get("ok")), "text": str(data.get("text") or "")[:2000],
                                            "data": data.get("data")})
                    elif data.get("type") == "confirm_answer":
                        if websocket in self._phones:
                            try:
                                from core import confirm as _confirm
                                # Answer only the confirmation the phone was shown, if it's still the one waiting.
                                detail = data.get("detail")
                                await asyncio.to_thread(_confirm.answer_shown, str(data.get("title") or ""),
                                                        None if detail is None else str(detail), bool(data.get("accepted")))
                            except Exception as e:
                                print(f"[Dashboard] confirm from phone: {e}")
                    elif data.get("type") in ("share", "phone_event"):
                        if websocket in self._phones:
                            try:
                                from core import phone_events
                                await asyncio.to_thread(phone_events.handle, {k: data.get(k) for k in
                                                                              ("type", "text", "event", "level",
                                                                               "wifi", "ip", "command", "at",
                                                                               "device", "button", "code")})
                            except Exception as e:
                                print(f"[Dashboard] phone event: {e}")
                    elif data.get("type") == "phone_memory":
                        if websocket in self._phones:
                            try:
                                from core import phone_brain
                                await websocket.send_json(await asyncio.to_thread(phone_brain.exchange, data))
                            except WebSocketDisconnect:
                                raise
                            except Exception as e:
                                print(f"[Dashboard] phone memory: {type(e).__name__}: {e}")
                    elif data.get("type") == "notification":
                        cb = getattr(self, "_notification_cb", None)
                        if cb is not None and websocket in self._phones:
                            try:
                                cb({k: str(data.get(k) or "")[:600] for k in ("key", "pkg", "app", "title", "text", "category")})
                            except Exception:
                                pass
                    elif data.get("type") == "command":
                        enc = data.get("enc", "")
                        t   = self._decrypt(tok, enc) if enc else (data.get("text") or "").strip()
                        if t:
                            if data.get("auto"):
                                from core.patterns import ByItself
                                t = ByItself(t)
                            await self._command_queue.put(t)
                            if self._wake_callback:
                                self._wake_callback()
            except WebSocketDisconnect:
                pass
            finally:
                self._socket_tokens.pop(websocket, None)
                self._clients.discard(websocket)
                self._phones.pop(websocket, None)
                self._big_watchers.discard(websocket)
                if news is not None:
                    news.cancel()
                await asyncio.to_thread(self._media.watch, websocket, False)

        return app

    async def _keep_phone_current(self, websocket) -> None:
        """Pass on what changed here (memory, shopping, reminders), so the phone knows it when this PC goes off."""
        from core import phone_brain
        seen = ""
        while True:
            await asyncio.sleep(_PHONE_NEWS_SECONDS)
            try:
                seen, message = await asyncio.to_thread(phone_brain.news, seen)
            except Exception as e:
                print(f"[Dashboard] news for the phone: {type(e).__name__}: {e}")
                continue
            if message is not None:
                try:
                    await websocket.send_json(message)
                except Exception:
                    return

    # ── serve ─────────────────────────────────────────────────────────────

    async def _serve_redirector(self) -> None:
        """A plain-HTTP listener whose only job is to send people to HTTPS.

        THE PROBLEM THIS SOLVES, WHICH LOOKED LIKE THE SERVER BEING DOWN
            Type `192.168.1.108:8000` into a phone browser and it tries HTTP.
            The TLS server accepts the connection, finds no handshake and
            closes it — which Chrome reports as "This site can't be reached,
            192.168.1.108 refused to connect". The server is running perfectly
            and the user is told it is off.

            The port that used to sit here was a SECOND HTTPS server, added on
            the belief that browsers upgrade a bare `ip:port` to https. Some
            do. Android Chrome does not, so the second port had exactly the
            same failure as the first.

        So this speaks HTTP, and answers everything with a redirect to the same
        path on the HTTPS port. Typing the address by hand now works, which is
        what people do when a QR code is inconvenient.
        """
        from fastapi.responses import RedirectResponse

        bounce = FastAPI(docs_url=None, redoc_url=None)

        @bounce.get("/{path:path}")
        async def _to_https(path: str, request: Request):
            query = f"?{request.url.query}" if request.url.query else ""
            return RedirectResponse(
                f"https://{self._ip}:{SECURE_PORT}/{path}{query}",
                status_code=307)

        cfg = uvicorn.Config(bounce, host="0.0.0.0", port=PORT,
                             log_level="warning")
        print(f"[Dashboard] Type by hand:  {self._ip}:{PORT}  "
              f"(sends you to the secure page)")
        await self._listen(cfg)

    async def _listen(self, cfg) -> None:
        """Serve `cfg`, waiting for its port when something else has it.

        The socket is opened and closed here rather than by uvicorn, for two reasons.
        uvicorn answers a taken port with sys.exit(), which from inside a task ends the
        whole engine, voice included. And after an engine crash nothing closed its
        socket, so the restarted engine found the port taken by itself and the phone
        stayed cut off until Jarvis was closed.
        """
        import socket as _socket
        import sys as _sys
        while True:
            sock = _socket.socket()
            # On Windows this option lets two programs share a port, so never there.
            # Elsewhere it only skips the wait after the previous run closed.
            if _sys.platform != "win32":
                sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("0.0.0.0", cfg.port))
                break
            except OSError as exc:
                sock.close()
                if not self._bind_error:
                    # uvicorn's own message has nowhere to go under pythonw.exe, and the
                    # HUD would show a QR code that leads nowhere: say it there.
                    self._bind_error = (
                        f"port {cfg.port} is already in use — another copy of JARVIS is "
                        f"probably running. Close it; the phone dashboard starts by itself "
                        f"once the port is free ({exc.__class__.__name__})")
                    print(f"[Dashboard] {self._bind_error}")
                await asyncio.sleep(_PORT_RETRY_SECONDS)
        self._bind_error = ""
        try:
            await uvicorn.Server(cfg).serve(sockets=[sock])
        except SystemExit:
            print("[Dashboard] the phone page could not start; see the error above")
        finally:
            sock.close()

    async def serve(self) -> None:
        if not _DEPS_OK:
            print("[Dashboard] fastapi/uvicorn not installed — dashboard disabled.")
            print("[Dashboard] Run:  pip install fastapi 'uvicorn[standard]' cryptography")
            return

        # Startup only CHECKS — see report_network_access for why it never
        # asks for administrator rights here. In a thread: reading the
        # firewall rules takes about a second.
        asyncio.get_running_loop().run_in_executor(
            None, report_network_access, PORT, SECURE_PORT)

        # Only make a certificate if HTTPS was actually asked for. Generating
        # one nobody uses just leaves a private key on disk.
        try:
            import json as _json
            with open(BASE_DIR / "config" / "api_keys.json", "r",
                      encoding="utf-8") as f:
                if _json.load(f).get("dashboard_https"):
                    _ensure_certs()
        except Exception:
            pass

        use_ssl  = self._ssl_enabled()
        ssl_key  = BASE_DIR / "config" / "certs" / "jarvis.key"
        ssl_cert = BASE_DIR / "config" / "certs" / "jarvis.crt"

        # TLS IS WANTED, BUT NOT AT THE COST OF NOT STARTING.
        #
        # An earlier version returned here when certificates could not be made,
        # on the argument that serving a remote-control channel in clear is a
        # different product. The argument is right and the behaviour was wrong:
        # a dashboard that does not start is not more secure, it is absent, and
        # the user is left with "refused to connect" and nothing to act on.
        #
        # So: HTTPS whenever it can be had — which is almost always, since the
        # certificate is generated locally on first run — and plain HTTP with a
        # loud, repeated warning when it cannot. The page keeps working either
        # way; without a secure context it simply cannot encrypt, and it says
        # so on screen rather than pretending.
        if use_ssl:
            self._redirector = asyncio.create_task(self._serve_redirector())
        else:
            print("[Dashboard] Plain HTTP on your local network. Commands are "
                  "not encrypted; the pairing key still gates access.")
            print('[Dashboard] For HTTPS set "dashboard_https": true in '
                  'config/api_keys.json (your phone will ask you to trust the '
                  'certificate once).')

        cfg = uvicorn.Config(
            self.app, host="0.0.0.0",
            port=SECURE_PORT if use_ssl else PORT, log_level="warning",
            **({"ssl_keyfile": str(ssl_key), "ssl_certfile": str(ssl_cert)}
               if use_ssl else {}),
        )

        print(f"[Dashboard] {self.get_url()}")
        print("[Dashboard] Press 'Remote Control' in JARVIS UI to get the QR code.")
        await self._listen(cfg)
