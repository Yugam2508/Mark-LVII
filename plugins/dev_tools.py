"""
plugins/dev_tools.py — small jobs around coding on this PC.

    "Which Python do I have?" / "check my dev tools"      versions  name= (optional)
    "Which SSH servers do I have?"                        ssh  what=list
    "Is the lab server up?" / "SSH into the lab server"   ssh  what=check / connect, name=
    "What's listening on this PC?"                        ports
    "Zip my thesis folder"                                zip  path=, to= (optional)

SSH names come from ~/.ssh/config; Jarvis never sees a key or password, it opens a
terminal where ssh asks for them itself. A zip never replaces an existing file.
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core import outcome

PLUGIN = {
    "name": "dev_tools",
    "description": (
        "Developer jobs on this PC. versions: which Python, git, Node, CUDA, LaTeX, Docker and so on are installed. "
        "ssh: the servers in the SSH config: list, check if one answers, or connect (opens a terminal). "
        "ports: every program listening for connections (one known port is system_insight). "
        "zip: pack a file or folder (unpacking is file_processor)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["versions", "ssh", "ports", "zip"]},
            "what": {"type": "STRING", "enum": ["list", "check", "connect"]},
            "name": {"type": "STRING", "description": "A tool, or a server's name in the SSH config"},
            "path": {"type": "STRING", "description": "zip: the file or folder"},
            "to": {"type": "STRING", "description": "zip: where to save it (default: next to it)"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Installed developer tools, SSH servers, listening ports, zip a folder.",
}

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WINDOWS = sys.platform.startswith("win")


# ── installed tools ───────────────────────────────────────────────────────────

TOOLS = {
    "Python": ["python", "--version"], "pip": ["pip", "--version"], "uv": ["uv", "--version"],
    "conda": ["conda", "--version"], "git": ["git", "--version"], "GitHub CLI": ["gh", "--version"],
    "Node": ["node", "--version"], "npm": ["npm", "--version"], "Java": ["java", "-version"],
    "GCC": ["gcc", "--version"], "CMake": ["cmake", "--version"], "Rust": ["rustc", "--version"],
    "Go": ["go", "version"], "Docker": ["docker", "--version"], "CUDA compiler": ["nvcc", "--version"],
    "NVIDIA driver": ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
    "LaTeX": ["pdflatex", "--version"], "Julia": ["julia", "--version"], "R": ["R", "--version"],
    "ffmpeg": ["ffmpeg", "-version"], "VS Code": ["code", "--version"], "Ollama": ["ollama", "--version"],
    "Claude Code": ["claude", "--version"],
}


def version_in(text: str) -> str:
    m = (re.search(r"release\s+(\d+(?:\.\d+)+)", text) or re.search(r"(?<![\w.])[vV]?(\d+(?:\.\d+)+)", text)
         or re.search(r"\b\w*?(\d+(?:\.\d+)+)", text))
    return m.group(1) if m else ""


def probe(cmd: list[str]) -> tuple[str, str]:
    """(version or '', what went wrong or '')."""
    exe = shutil.which(cmd[0])
    if not exe:
        return "", "not installed"
    if "WindowsApps" in exe and cmd[0].startswith("python") and os.path.getsize(exe) == 0:
        return "", "only the Microsoft Store shortcut"
    try:
        r = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=8, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return "", "installed, but it did not answer"
    except OSError as e:
        return "", f"installed, but it did not start: {e.strerror or e}"
    v = version_in((r.stdout or "") + "\n" + (r.stderr or ""))
    return (v, "") if v and r.returncode == 0 else ("", f"installed, but it failed (exit code {r.returncode})")


def versions(p: dict, player) -> str:
    name = str(p.get("name") or "").strip()
    low = name.lower()
    want = {k: c for k, c in TOOLS.items() if not low or low in (k.lower(), c[0].lower())} \
        or {k: c for k, c in TOOLS.items() if low in k.lower()}
    if not want:
        if not re.fullmatch(r"[\w.+-]{1,40}", name):
            return outcome.ask("versions", "Which tool?")
        exe = shutil.which(name)
        return (outcome.done("versions", tool=name, found=exe) if exe
                else outcome.failed("versions", f"{name} is not on the PATH"))
    with ThreadPoolExecutor(8) as pool:
        got = dict(zip(want, pool.map(probe, want.values())))
    if name:
        return outcome.done("versions", **{k.replace(" ", "_"): v or why for k, (v, why) in got.items()},
                            jarvis_runs_on=f"Python {sys.version.split()[0]}" if "Python" in got else None)
    have = [f"{k} {v}" for k, (v, _) in got.items() if v]
    broken = [f"{k}: {why}" for k, (v, why) in got.items() if not v and why != "not installed"]
    missing = [k for k, (_, why) in got.items() if why == "not installed"]
    _show(player, "DEVELOPER TOOLS", "\n".join(have) + ("\n\n" + "\n".join(broken) if broken else "")
          + "\n\nNot on the PATH: " + (", ".join(missing) or "none"))
    return outcome.done("versions", installed=", ".join(have), broken="; ".join(broken) or None,
                        not_on_the_path=", ".join(missing) or None)


# ── SSH ───────────────────────────────────────────────────────────────────────

def parse_ssh(path: Path, depth: int = 0) -> list[dict]:
    """The named hosts of an ssh config: [{'name','host','user','port','proxy'}]."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[dict] = []
    block: list[dict] = []
    for line in lines:
        m = re.match(r"\s*([A-Za-z]+)(?:\s*=\s*|\s+)(.+?)\s*$", line)
        if not m:
            continue
        key, val = m.group(1).lower(), m.group(2).strip('"')
        if key == "include" and depth < 3:
            for pat in val.split():
                f = Path(pat.strip('"')).expanduser()
                f = f if f.is_absolute() else Path.home() / ".ssh" / f
                try:
                    for inc in sorted(f.parent.glob(f.name)):
                        out += parse_ssh(inc, depth + 1)
                except (OSError, ValueError):
                    pass
        elif key == "host":
            block = [{"name": n, "host": n, "user": "", "port": 22, "proxy": False}
                     for n in val.replace('"', "").split() if not re.search(r"[*?!]", n) and not n.startswith("-")]
            out += block
        elif key == "match":
            block = []
        else:
            for h in block:
                if key == "hostname" and h["host"] == h["name"]:
                    h["host"] = val.replace("%h", h["name"])
                elif key == "user" and not h["user"]:
                    h["user"] = val
                elif key == "port" and val.isdigit():
                    h["port"] = int(val)
                elif key in ("proxyjump", "proxycommand") and val.lower() != "none":
                    h["proxy"] = True
    seen: dict[str, dict] = {}
    for h in out:
        seen.setdefault(h["name"], h)
    return list(seen.values())


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def ssh(p: dict, player) -> str:
    hosts = parse_ssh(Path.home() / ".ssh" / "config")
    if not hosts:
        return outcome.failed("ssh", "there are no named servers in the .ssh/config file in the home folder")
    name, what = str(p.get("name") or "").strip(), str(p.get("what") or "").strip().lower()
    if not name and what in ("", "list"):
        return outcome.done("ssh_list", servers="; ".join(
            f"{h['name']} ({h['user'] + '@' if h['user'] else ''}{h['host']})" for h in hosts))
    want = _squash(re.sub(r"\b(?:the|server|machine)\b", "", name.lower())) or _squash(name)
    hits = [h for h in hosts if _squash(h["name"]) == want] or [h for h in hosts if want and want in _squash(h["name"])]
    if len(hits) != 1:
        return outcome.ask("ssh", "Which server: " + ", ".join(h["name"] for h in hits or hosts) + "?")
    h = hits[0]
    if what == "connect":
        exe = shutil.which("ssh")
        if not exe:
            return outcome.failed("ssh_connect", "the ssh program is not installed")
        if not WINDOWS:
            return outcome.failed("ssh_connect", "opening a terminal works on Windows only")
        # Not CREATE_NO_WINDOW: this console is where the user types.
        proc = subprocess.Popen([exe, h["name"]], creationflags=subprocess.CREATE_NEW_CONSOLE)
        time.sleep(1.5)
        if proc.poll() is not None:
            return outcome.failed("ssh_connect", f"ssh closed at once with code {proc.returncode}", server=h["name"])
        return outcome.unverified("ssh_connect", "a terminal is open; only the user can see if the login worked",
                                  server=h["name"])
    if h["proxy"]:
        return outcome.unverified("ssh_check", "it is reached through another server, so I can't test it directly",
                                  server=h["name"])
    t0 = time.perf_counter()
    try:
        with socket.create_connection((h["host"], h["port"]), timeout=4) as s:
            ms = round((time.perf_counter() - t0) * 1000)
            s.settimeout(3)
            try:
                banner = s.recv(64)
            except OSError:
                banner = b""
    except OSError as e:
        return outcome.done("ssh_check", server=h["name"], answers=False, reason=str(e)[:80],
                            note="it may be off, or need the VPN")
    return outcome.done("ssh_check", server=h["name"], answers=True, took_ms=ms, is_ssh=banner.startswith(b"SSH-"))


# ── listening ports ───────────────────────────────────────────────────────────

def listeners() -> list[dict]:
    import psutil
    found: dict[tuple, dict] = {}
    names: dict[int, str] = {}
    for c in psutil.net_connections(kind="tcp"):
        if c.status != psutil.CONN_LISTEN or not c.laddr:
            continue
        pid = c.pid or 0
        if pid not in names:
            try:
                names[pid] = psutil.Process(pid).name() if pid else "Windows"
            except psutil.Error:
                names[pid] = "unknown"
        row = found.setdefault((c.laddr.port, pid), {"port": c.laddr.port, "pid": pid, "name": names[pid], "open": False})
        row["open"] |= not (c.laddr.ip.startswith("127.") or c.laddr.ip == "::1")
    return sorted(found.values(), key=lambda r: r["port"])


def ports(p: dict, player) -> str:
    import psutil
    try:
        rows = listeners()
    except psutil.AccessDenied:
        return outcome.failed("ports", "the system did not allow listing connections")
    out, local = [r for r in rows if r["open"]], [r for r in rows if not r["open"]]
    text = lambda rs: "\n".join(f"{r['port']:>6}  {r['name']} ({r['pid']})" for r in rs) or "none"  # noqa: E731
    _show(player, "LISTENING PORTS", f"Other devices can try these (the firewall may still block them)\n{text(out)}"
                                     f"\n\nThis PC only\n{text(local)}")
    apps: dict[str, list[str]] = {}
    for r in out:
        apps.setdefault(r["name"], []).append(str(r["port"]))
    return outcome.done("ports", total=len(rows), beyond_this_pc="; ".join(
        f"{n} on {', '.join(v[:4])}" for n, v in list(apps.items())[:12]) or "none", this_pc_only=len(local),
        note="the full list is on screen; the firewall may still block these")


# ── zip ───────────────────────────────────────────────────────────────────────

_BACKGROUND = 150e6         # above this the packing goes on in the background


def _members(src: Path, skip: Path) -> list[Path]:
    if src.is_file():
        return [src]
    out = []
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if not (Path(root) / d).is_symlink()]
        out += [f for f in (Path(root) / n for n in files) if f != skip and not f.is_symlink()]
        if not files and not dirs and Path(root) != src:
            out.append(Path(root))
    return out


def pack(src: Path, dest: Path, members: list[Path]) -> tuple[int, list[str]]:
    """(files packed, files that couldn't be read). The real name appears only once it is whole."""
    part = dest.with_name(dest.name + ".part")
    missed, n = [], 0
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
            for f in members:
                if f == part:
                    continue
                name = f.relative_to(src.parent)
                try:
                    with open(f, "rb") if f.is_file() else open(os.devnull, "rb"):
                        pass
                except OSError:
                    missed.append(str(name))
                    continue
                z.write(f, name)
                n += f.is_file()
        with zipfile.ZipFile(part) as z:
            bad = z.testzip()
        if bad:
            raise OSError(f"{bad} did not read back correctly")
        if dest.exists():
            raise FileExistsError(f"{dest.name} appeared meanwhile")
        os.rename(part, dest)
    finally:
        part.unlink(missing_ok=True)
    return n, missed


def zip_up(p: dict, player) -> str:
    from actions.file_controller import _is_safe_path, _resolve_path
    raw = str(p.get("path") or "").strip()
    if not raw:
        return outcome.ask("zip", "Which file or folder?")
    src = _resolve_path(raw).resolve()
    if not src.exists():
        return outcome.failed("zip", f"{src} does not exist")
    dest = _resolve_path(str(p["to"])).resolve() if p.get("to") else src.parent / (src.name if src.is_dir() else src.stem)
    if dest.is_dir() and p.get("to"):
        dest = dest / (src.name if src.is_dir() else src.stem)
    if dest.suffix.lower() != ".zip":
        dest = dest.with_name(dest.name + ".zip")
    if not (_is_safe_path(src) and _is_safe_path(dest)) or src == Path.home().resolve():
        return outcome.failed("zip", "I only zip files and folders inside your own folders")
    if not dest.parent.is_dir():
        return outcome.failed("zip", f"the folder {dest.parent} does not exist")
    stem, i = dest.stem, 2
    while dest.exists():
        dest = dest.with_name(f"{stem} ({i}).zip")
        i += 1
    members = _members(src, dest)
    size = sum(f.stat().st_size for f in members if f.is_file())
    if not any(f.is_file() for f in members):
        return outcome.failed("zip", "there are no files in it")
    if size > shutil.disk_usage(dest.parent).free * 0.95:
        return outcome.failed("zip", "there may not be enough free space for it")

    def work() -> str:
        try:
            n, missed = pack(src, dest, members)
        except Exception as e:
            return outcome.failed("zip", str(e)[:200])
        facts = dict(path=str(dest), files=n, size=f"{dest.stat().st_size / 1e6:.1f} MB", was=f"{size / 1e6:.1f} MB")
        if missed:
            return outcome.unverified("zip", f"{len(missed)} files could not be read and are not in it: "
                                      + ", ".join(missed[:4]), **facts)
        return outcome.done("zip", **facts)

    if size < _BACKGROUND:
        return work()

    def later() -> None:
        from core import addons
        res = work()
        ok = res.startswith("status=done")
        addons.notify("ZIP READY" if ok else "ZIP PROBLEM", f"{dest.name}\n{res}",
                      "Tell the user in one short sentence how the zip they asked for turned out: "
                      + outcome.untrusted(res), kind="info" if ok else "warn", asked=True)
    threading.Thread(target=later, daemon=True, name="zip").start()
    return outcome.started("zip", path=str(dest), size=f"{size / 1e6:.0f} MB", note="you will hear when it is ready")


def _show(player, title: str, text: str) -> None:
    if player is not None:
        try:
            player.show_content(title, text)
        except Exception:
            pass


ACTIONS = {"versions": versions, "ssh": ssh, "ports": ports, "zip": zip_up}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "").strip().lower()
    fn = ACTIONS.get(action)
    if fn is None:
        return outcome.failed("dev_tools", f"unknown action {action or '(none)'}")
    try:
        return fn(p, player)
    except Exception as e:
        return outcome.failed(action, str(e)[:200])
