"""
plugins/wallpaper_daily.py — a new desktop wallpaper every day (Bing picture of the day or NASA's APOD).

    "Change my wallpaper to today's Bing picture"    action=now source=bing
    "Give me the NASA picture of the day"            action=now source=nasa
    "New wallpaper every morning at 8"               action=on time=08:00
    "Stop changing my wallpaper"                     action=off
    "What's today's wallpaper / who took it?"        action=what
    "Keep this wallpaper" / "save it to favourites"  action=keep
    "Wallpaper status"                               action=status

Pictures go to ~/Pictures/JARVIS Wallpapers/<date> <source>.jpg and are set through actions/desktop.py
(set_wallpaper, which reads the result back). Only the 30 newest downloads are kept; the Favourites
folder inside is never touched. If the PC was off at the chosen time, the change happens at the next
check that day. Settings are per PC in wallpaper_daily.json (source, time, last_date, last_title, ...).
"""
from __future__ import annotations

import datetime as dt
import json
import shutil
import threading
import time
from pathlib import Path

from core import outcome

SOURCES = ("bing", "nasa")
KEEP_NEWEST = 30
TICK_S = 120.0
API_TIMEOUT = 10
DOWNLOAD_TIMEOUT = 40
MAX_BYTES = 60 * 1024 * 1024
BING_URL = "https://www.bing.com/HPImageArchive.aspx?format=js&idx=0&n=1&mkt=en-US"
NASA_URL = "https://api.nasa.gov/planetary/apod?api_key=DEMO_KEY"
NASA_BACK_DAYS = 3
DEFAULTS = {"enabled": False, "source": "bing", "time": "09:00", "last_date": "", "last_title": "",
            "last_credit": "", "last_text": "", "last_source": "", "last_file": ""}
_lock = threading.Lock()
_started = [False]


# ── settings ────────────────────────────────────────────────────────────────
def _file() -> Path:
    from memory.config_manager import CONFIG_DIR
    return Path(CONFIG_DIR) / "wallpaper_daily.json"


def load() -> dict:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return {**DEFAULTS, **data} if isinstance(data, dict) else dict(DEFAULTS)
    except Exception:
        return dict(DEFAULTS)


def save(cfg: dict) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    tmp.replace(f)


def _folder() -> Path:
    return Path.home() / "Pictures" / "JARVIS Wallpapers"


# ── pure logic ──────────────────────────────────────────────────────────────
def parse_hm(text: str) -> str:
    """'9:5' / '09:00' / '8' -> 'HH:MM'. Raises ValueError."""
    t = str(text).strip()
    if ":" not in t:
        t += ":00"
    h, m = t.split(":", 1)
    h, m = int(h), int(m)
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError(text)
    return f"{h:02d}:{m:02d}"


def is_due(cfg: dict, now: dt.datetime) -> bool:
    """On, not yet done today, and the set time has passed (also covers a PC that was off at that time)."""
    if not cfg.get("enabled"):
        return False
    if cfg.get("last_date") == now.date().isoformat():
        return False
    try:
        return now.strftime("%H:%M") >= parse_hm(cfg.get("time") or "09:00")
    except Exception:
        return False


def parse_bing(data: dict) -> dict | None:
    """Bing HPImageArchive JSON -> {url, fallback_url, title, credit, text} (UHD preferred)."""
    try:
        img = data["images"][0]
    except Exception:
        return None
    if not isinstance(img, dict):
        return None
    base = str(img.get("urlbase") or "")
    url = str(img.get("url") or "")
    if not base and not url:
        return None
    fallback = ("https://www.bing.com" + url) if url.startswith("/") else url
    uhd = ("https://www.bing.com" + base + "_UHD.jpg") if base.startswith("/") else ""
    chosen = uhd or fallback
    if not chosen:
        return None
    title = str(img.get("title") or "").strip()
    credit = str(img.get("copyright") or "").strip()
    return {"url": chosen, "fallback_url": fallback if fallback != chosen else "", "title": title or "Bing picture of the day",
            "credit": credit, "text": credit}


def parse_nasa(data: dict) -> dict | None:
    """APOD JSON -> {url, title, credit, text, date}; None when it is a video (or anything but an image)."""
    if not isinstance(data, dict) or str(data.get("media_type") or "image").lower() != "image":
        return None
    url = str(data.get("hdurl") or data.get("url") or "")
    if not url.startswith("http"):
        return None
    credit = str(data.get("copyright") or "").strip().replace("\n", " ")
    return {"url": url, "fallback_url": str(data.get("url") or "") if data.get("hdurl") else "",
            "title": str(data.get("title") or "NASA picture of the day").strip(),
            "credit": f"NASA APOD, {credit}" if credit else "NASA APOD",
            "text": str(data.get("explanation") or "").strip(), "date": str(data.get("date") or "")}


def wallpaper_name(date: dt.date, source: str) -> str:
    return f"{date.isoformat()} {source}.jpg"


def cleanup_selection(files: list[Path], keep: int = KEEP_NEWEST) -> list[Path]:
    """The files to delete: all but the `keep` newest (by name, which starts with the date), skipping
    anything inside a Favourites folder."""
    mine = [f for f in files if "favourites" not in {p.lower() for p in Path(f).parts[:-1]}
            and Path(f).suffix.lower() == ".jpg"]
    mine.sort(key=lambda f: Path(f).name, reverse=True)
    return mine[keep:]


# ── network ─────────────────────────────────────────────────────────────────
def _get_json(url: str) -> dict:
    import requests
    r = requests.get(url, timeout=API_TIMEOUT, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    return r.json()


def _fetch_info(source: str) -> dict:
    """Today's picture info, or raises RuntimeError with a reason."""
    if source == "bing":
        info = parse_bing(_get_json(BING_URL))
        if not info:
            raise RuntimeError("Bing returned no picture")
        return info
    today = dt.date.today()
    for back in range(NASA_BACK_DAYS + 1):
        url = NASA_URL if back == 0 else f"{NASA_URL}&date={(today - dt.timedelta(days=back)).isoformat()}"
        try:
            info = parse_nasa(_get_json(url))
        except Exception:
            if back == 0:
                raise
            continue
        if info:
            return info
    raise RuntimeError("NASA's picture of the day is a video, and so were the last few days")


def _download(url: str, dest: Path) -> None:
    import requests
    tmp = dest.with_suffix(".part")
    with requests.get(url, timeout=DOWNLOAD_TIMEOUT, stream=True, headers={"User-Agent": "Mozilla/5.0"}) as r:
        r.raise_for_status()
        ctype = str(r.headers.get("Content-Type", "")).lower()
        if ctype and not ctype.startswith("image/"):
            raise RuntimeError(f"not a picture ({ctype})")
        size = 0
        with open(tmp, "wb") as fh:
            for chunk in r.iter_content(65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise RuntimeError("picture is too large")
                fh.write(chunk)
    if size < 1024:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("empty download")
    tmp.replace(dest)


def _cleanup() -> None:
    try:
        folder = _folder()
        for f in cleanup_selection([p for p in folder.glob("*.jpg") if p.is_file()]):
            try:
                f.unlink()
            except Exception:
                pass
    except Exception:
        pass


def _apply(source: str) -> str:
    """Fetch, save, set. Returns an outcome string; never raises."""
    if source not in SOURCES:
        return outcome.failed("wallpaper_now", "the sources are 'bing' and 'nasa'")
    try:
        info = _fetch_info(source)
    except Exception as e:
        return outcome.failed("wallpaper_now", f"could not get today's {source} picture: {str(e)[:120]}")
    folder = _folder()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / wallpaper_name(dt.date.today(), source)
        try:
            _download(info["url"], dest)
        except Exception:
            if not info.get("fallback_url"):
                raise
            _download(info["fallback_url"], dest)
    except Exception as e:
        return outcome.failed("wallpaper_now", f"download failed: {str(e)[:120]}")
    from actions import desktop
    result = str(desktop.set_wallpaper(str(dest)))
    ok = not outcome.is_problem(result) and not result.startswith("status=failed")
    if result.startswith("status=failed"):
        return result
    with _lock:
        cfg = load()
        cfg.update(last_date=dt.date.today().isoformat(), last_title=info["title"], last_credit=info["credit"],
                   last_text=info["text"][:3000], last_source=source, last_file=str(dest))
        save(cfg)
    _cleanup()
    if ok:
        return outcome.done("wallpaper_now", source=source, title=info["title"], file=dest.name)
    return outcome.unverified("wallpaper_now", "the wallpaper was set but the change could not be confirmed",
                              source=source, title=info["title"])


# ── background loop ─────────────────────────────────────────────────────────
def _loop() -> None:
    while True:
        try:
            cfg = load()
            if not cfg.get("enabled"):
                with _lock:
                    _started[0] = False
                return
            if is_due(cfg, dt.datetime.now()):
                result = _apply(cfg.get("source") if cfg.get("source") in SOURCES else "bing")
                if result.startswith("status=failed"):
                    # Try again at the next check, but not more often than every 30 minutes.
                    time.sleep(1800)
                    continue
                try:
                    from core import addons
                    c = load()
                    addons.notice("New wallpaper", c.get("last_title", ""), "info")
                except Exception:
                    pass
        except Exception as e:
            print(f"[wallpaper_daily] {e}")
        time.sleep(TICK_S)


def _ensure_loop() -> None:
    with _lock:
        if _started[0]:
            return
        _started[0] = True
    threading.Thread(target=_loop, name="wallpaper_daily", daemon=True).start()


def _resume() -> None:
    try:
        if load().get("enabled"):
            _ensure_loop()
    except Exception:
        pass


# ── plugin ──────────────────────────────────────────────────────────────────
PLUGIN = {
    "name": "wallpaper_daily",
    "description": (
        "A new desktop wallpaper every day from Bing's picture of the day or NASA's astronomy picture of the day. "
        "now sets today's picture (source = bing | nasa); on turns on the daily change at a time (HH:MM, default "
        "09:00); off stops it; what tells today's title, credit and description; keep copies today's picture "
        "to the Favourites folder; status. Pictures are saved in Pictures/JARVIS Wallpapers (30 newest kept)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["now", "on", "off", "what", "keep", "status"]},
            "source": {"type": "STRING", "enum": ["bing", "nasa"]},
            "time": {"type": "STRING", "description": "Daily time, HH:MM (default 09:00)"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Daily wallpaper from Bing or NASA: now / on / off / what / keep / status.",
}


def _show(player, title: str, text: str) -> None:
    try:
        if player is not None:
            player.show_content(title, text)
    except Exception:
        pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status").lower()
    try:
        cfg = load()
        src = str(parameters.get("source") or "").lower()
        if src and src not in SOURCES:
            return outcome.failed(f"wallpaper_{action}", "the sources are 'bing' and 'nasa'")
        if action == "now":
            result = _apply(src or cfg.get("source") or "bing")
            c = load()
            if not outcome.is_problem(result) and not result.startswith("status=failed") and c.get("last_title"):
                _show(player, c["last_title"], f"{c['last_credit']}\n\n{c['last_text']}".strip())
            return result
        if action == "on":
            t = parse_hm(parameters.get("time") or cfg.get("time") or "09:00")
            with _lock:
                cfg.update(enabled=True, time=t)
                if src:
                    cfg["source"] = src
                save(cfg)
            _ensure_loop()
            return outcome.done("wallpaper_on", source=cfg["source"], time=t)
        if action == "off":
            with _lock:
                cfg["enabled"] = False
                save(cfg)
            return outcome.done("wallpaper_off")
        if action == "status":
            return outcome.done("wallpaper_status", enabled=cfg["enabled"], source=cfg["source"], time=cfg["time"],
                                last_date=cfg["last_date"] or None, last_title=cfg["last_title"] or None)
        if action == "what":
            if not cfg.get("last_title"):
                return outcome.failed("wallpaper_what", "no daily wallpaper has been set yet; say 'new wallpaper' first")
            body = f"{cfg['last_title']}\n{cfg['last_credit']}\n\n{cfg['last_text']}".strip()
            _show(player, "Today's wallpaper", body)
            return outcome.done("wallpaper_what", source=cfg["last_source"]) + "\n" + outcome.untrusted("wallpaper", body)
        if action == "keep":
            f = Path(cfg.get("last_file") or "")
            if not f.is_file():
                return outcome.failed("wallpaper_keep", "there is no downloaded wallpaper to keep yet")
            fav = _folder() / "Favourites"
            fav.mkdir(parents=True, exist_ok=True)
            dest = fav / f.name
            shutil.copy2(f, dest)
            if not dest.is_file():
                return outcome.failed("wallpaper_keep", "the copy did not appear")
            return outcome.done("wallpaper_keep", file=dest.name, folder="Pictures/JARVIS Wallpapers/Favourites")
        return outcome.failed("wallpaper_daily", "action should be now, on, off, what, keep or status")
    except ValueError:
        return outcome.failed("wallpaper_on", "the time needs to look like 08:30")
    except Exception as e:
        return outcome.failed(f"wallpaper_{action}", str(e)[:160])


_resume()
