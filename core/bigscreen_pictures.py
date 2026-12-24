"""
core/bigscreen_pictures.py — the picture for "show me ..." on the big screen.

    find("chart", "Nvidia this year")          a price chart, or the last chart a tool drew ("that fit")
    find("map", "home to Harbour Pier")      a dark map with the route, from OpenStreetMap
    find("page", "figure 2")                   a page or an equation of the paper being read, or of one named
    find("photo", "the Eiffel Tower")          the user's own picture, else Wikipedia's
    find("", "Tokyo to Osaka")                 worked out from the words

Each gives {"scene": {kind: "image", ...}} or {"error": "a sentence that says what to try"}, within LIMIT seconds, never raises.
No Qt here. The image is a path for a chart on disk and PNG or JPEG bytes for the rest, so a map of someone's home or a turned
copy of a photo is never left lying in a folder.

WHAT LEAVES THIS COMPUTER
    A place name goes to Nominatim, two points to OSRM, tile numbers to OpenStreetMap, the name of a share to Yahoo. The words of
    a photo go to Wikipedia only when nothing of the user's own matches and they don't sound personal: "my ..." never does.
    The home address is looked up as travel_advisor always did, and is called "home" everywhere: on the map, in say, title and note.

TILES (https://operations.osmfoundation.org/policies/tiles/)
    The app's own name as User-Agent, two connections, no more than MAX_TILES a map, only what is on screen, kept at least seven
    days and then asked for again with their ETag. The credit is drawn on the map itself. They live in the per-user app folder,
    which no device sync copies.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import math
import os
import re
import sys
import threading
import time
import unicodedata
from collections import deque
from pathlib import Path
from urllib.parse import quote, urlsplit

LIMIT = 8.0                             # seconds for everything
REPORTS = Path(__file__).resolve().parent.parent / "reports"

TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
TILE_HOSTS = {"tile.openstreetmap.org"}
OSM_CREDIT = "© OpenStreetMap contributors"
MAX_TILES, CONNECTIONS = 20, 2
KEEP_S = 7 * 86400
KEEP_FILES = 4000                       # about 100 MB
TILE = 256
SIZE = (1600, 900)
VIEW = (1024, 576)                      # what the picture covers in tile pixels: at most 5 x 4 tiles wherever it falls

WIKI_HOSTS, WIKI_IMAGE_HOSTS = {"en.wikipedia.org"}, {"upload.wikimedia.org"}
MAX_JSON, MAX_TILE, MAX_IMAGE, MAX_FILE = 2_000_000, 1_000_000, 15_000_000, 120_000_000
FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF")      # not EPS and the like, which start other programs
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic", ".heif"}

_shown: deque = deque(maxlen=8)         # (time, path, title), newest last
_lock = threading.RLock()
_connections = threading.BoundedSemaphore(CONNECTIONS)
_local = threading.local()
_places: dict[str, dict] = {}
_papers: dict[tuple, object] = {}


class NoPicture(RuntimeError):
    """A plain sentence about why there is nothing to show."""


# ── words ─────────────────────────────────────────────────────────────────────

def _clean(text, limit: int = 120) -> str:
    """Text from a file name or the internet as one short plain line: no markup, no control or direction characters."""
    s = re.sub(r"<[^<>]{0,200}>", " ", str(text or "")[:4000])
    s = "".join(c if unicodedata.category(c)[0] != "C" else " " for c in s)
    s = " ".join(s.replace("<", " ").replace(">", " ").split())
    return s if len(s) <= limit else s[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(c)).lower()


_ASKING = re.compile(r"^\W*(?:(?:hey |ok )?jarvis\b\W*)?(?:(?:please|can you|could you)\s+)*"
                     r"(?:(?:show|give|get|find|put up|pull up|bring up|display|open)\s+(?:me\s+|us\s+)?)?", re.I)
_SMALL = {"the", "a", "an", "of", "on", "in", "at", "to", "for", "from", "with", "and", "my", "our", "me", "that", "this", "please",
          "photo", "photos", "photograph", "picture", "pictures", "pic", "pics", "image", "images", "some", "one", "by"}


def _plain(what) -> str:
    s = " ".join(str(what or "")[:300].replace("’", "'").split())
    s = _ASKING.sub("", s, count=1)
    s = re.sub(r"\s+(?:on|onto) (?:the |my )?(?:big screen|wall|screen|tv|monitor)\b", "", s, flags=re.I)
    return re.sub(r"[\s,]*\bplease\b", "", s, flags=re.I).strip(" ?!.,")


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[^\W_]+", _fold(text)) if w not in _SMALL]


# ── what tools have shown ─────────────────────────────────────────────────────

def note_image(path, title="") -> None:
    """A tool has just shown this picture."""
    if path and isinstance(path, (str, os.PathLike)):
        with _lock:
            _shown.append((time.time(), str(path), _clean(title)))


def last_image() -> dict | None:
    """{"path", "title", "at"} of the newest picture a tool showed that is still there."""
    return next(iter(_noted()), None)


def _noted() -> list[dict]:
    with _lock:
        rows = list(reversed(_shown))
    return [{"path": p, "title": t, "at": at} for at, p, t in rows if os.path.isfile(p)]


# ── the network ───────────────────────────────────────────────────────────────

def _left(end: float) -> float:
    left = end - time.monotonic()
    if left <= 0.05:
        raise NoPicture("That took too long, so I stopped. Try again in a moment.")
    return left


def _http(url: str, *, params=None, headers=None, timeout: float = 5.0):
    """One GET. A redirect is an answer, not followed. The tests replace this."""
    import requests
    from plugins.travel_advisor import USER_AGENT
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
    return _local.session.get(url, params=params, timeout=timeout, stream=True, allow_redirects=False,
                              headers={"User-Agent": USER_AGENT, **(headers or {})})


def _allowed(url: str, hosts: set[str]) -> bool:
    try:
        u = urlsplit(url)
        return u.scheme == "https" and u.hostname in hosts and u.port in (None, 443) and not u.username and not u.password
    except ValueError:
        return False


def _download(url: str, hosts: set[str], limit: int, end: float, params=None, headers=None) -> tuple[int, dict, bytes]:
    """(status, headers, body) from one of `hosts` and nowhere else, at most `limit` bytes, before `end`."""
    if not _allowed(url, hosts):
        raise NoPicture("The picture is at an address I don't fetch from. Try another subject.")
    r = _http(url, params=params, headers=headers, timeout=min(5.0, _left(end)))
    try:
        if r.status_code != 200:
            return r.status_code, {k.lower(): v for k, v in r.headers.items()}, b""
        body = bytearray()
        for chunk in r.iter_content(65536):
            body += chunk
            if len(body) > limit:
                raise NoPicture("That picture is too large to fetch. Try another one.")
            _left(end)
        return 200, {k.lower(): v for k, v in r.headers.items()}, bytes(body)
    finally:
        r.close()


# ── pictures from files and bytes ─────────────────────────────────────────────

def _fit(source, box=(2560, 1600)) -> bytes:
    """A photo as JPEG bytes: turned the way it was taken, no larger than a wall needs, without the place it was taken at."""
    from PIL import Image, ImageOps
    with Image.open(source, formats=FORMATS) as im:
        if im.width * im.height > 120_000_000 or min(im.size) < 1:
            raise ValueError("too large")
        im.draft("RGB", (box[0] * 2, box[1] * 2))       # a phone's 50 megapixels decode at half size
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
            im = im.convert("RGBA")
            flat = Image.new("RGBA", im.size, (8, 14, 26, 255))
            im = Image.alpha_composite(flat, im)
        im = im.convert("RGB")
        im.thumbnail(box, Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, "JPEG", quality=92)
    return out.getvalue()


def _opens(path: str) -> bool:
    try:
        from PIL import Image
        with Image.open(path, formats=FORMATS) as im:
            return 0 < im.width * im.height <= 120_000_000
    except Exception:
        return False


def _scene(kind: str, image, title: str, say: str, *, label="", note="", more="", credit="", cues=()) -> dict:
    title = _clean(title)
    return {"scene": {"id": f"image-{kind}", "kind": "image", "label": label, "title": title, "note": note, "tone": "",
                      "cues": [c for c in cues or [title] if c], "say": say, "more": more, "image": image, "credit": credit}}


# ── charts ────────────────────────────────────────────────────────────────────

_CHART_WORDS = {"chart", "charts", "graph", "graphs", "plot", "plots", "last", "latest", "it", "again", "result", "results", "curve",
                "you", "made", "drew", "just", "we", "had", "earlier", "figure", "which"}
_COUNT = {"a": 1, "one": 1, "two": 2, "three": 3, "five": 5, "six": 6, "ten": 10}
_PERIOD = re.compile(r"\b(?:(?:over|for|in|during|since)\s+)?(?:the\s+)?(?:(this|last|past)\s+)?(\d{1,2}|a|one|two|three|five|six|ten)?[\s-]*"
                     r"(day|week|month|year)s?\b", re.I)


def _period(text: str) -> tuple[str, str, str]:
    """('Nvidia this year') -> ('Nvidia', '1y', 'this year'): what is left, the range to fetch, how to say it."""
    m = _PERIOD.search(text)
    if not m or not (m[1] or m[2]):                     # "ten year yield" is the name of one
        return text, "6mo", "the past 6 months"
    rest = " ".join((text[:m.start()] + " " + text[m.end():]).split())
    n = int(m[2]) if (m[2] or "").isdigit() else _COUNT.get((m[2] or "one").lower(), 1)
    unit = m[3].lower()
    if (m[1] or "").lower() == "this" and unit == "year":
        return rest, "1y", "this year"
    days = n * {"day": 1, "week": 7, "month": 30.5, "year": 365}[unit]
    for rng, up_to, said in (("5d", 7, "the past 5 trading days"), ("1mo", 31, "the past month"), ("3mo", 92, "the past 3 months"),
                             ("6mo", 184, "the past 6 months"), ("1y", 366, "the past year"), ("2y", 731, "the past 2 years"),
                             ("5y", 1830, "the past 5 years"), ("10y", 1e9, "the past 10 years")):
        if days <= up_to:
            return rest, rng, said
    return rest, "1y", "the past year"


def _drawn(words: list[str]) -> dict | None:
    """The newest picture tools showed or saved whose title or file name has all `words`."""
    def has(row) -> bool:
        text = _fold(f"{row['title']} {Path(row['path']).stem}")
        return all(re.search(rf"(?<![^\W\d_]){re.escape(w)}", text) for w in words)

    rows = [r for r in _noted() if has(r)]
    if not rows:
        files = []
        for p in REPORTS.rglob("*.png") if REPORTS.is_dir() else ():
            try:
                files.append({"path": str(p), "title": "", "at": p.stat().st_mtime})
            except OSError:
                continue
        rows = sorted((r for r in files if has(r)), key=lambda r: -r["at"])
    return next((r for r in rows[:5] if _opens(r["path"])), None)


def _name_of(row: dict) -> str:
    stem = re.sub(r"^\d{8}-\d{6}-", "", Path(row["path"]).stem)
    return row["title"] or _clean(re.sub(r"[_\-]+", " ", stem), 80) or "Chart"


def _chart(what: str, end: float) -> dict:
    from plugins import markets
    rest, rng, said = _period(what)
    known = markets._known(what)                        # "10 year" is a yield before it is a period
    if known:
        rest, rng, said = what, "6mo", "the past 6 months"
    rest = " ".join(w for w in rest.split() if re.sub(r"'s$", "", _fold(w)) not in ("chart", "graph", "plot", "price", "prices", "stock", "share", "shares"))
    rest = re.sub(r"^(?:(?:the|a|of|for|how)\s+)+|(?:'s|\s+(?:of|for|the|has done|did|is doing))$", "", rest, flags=re.I).strip()
    known = known or markets._known(rest)
    words = [w for w in _words(what) if w not in _CHART_WORDS]
    if not known:
        row = _drawn(words)
        if row:
            when = dt.datetime.fromtimestamp(row["at"])
            on = f"{when:%H:%M}" if when.date() == dt.date.today() else f"{when.day} {when:%B, %H:%M}"
            name = _name_of(row)
            return _scene("chart", row["path"], name, f"The chart “{name}”, drawn at {on}." if ":" in on[:3] else
                          f"The chart “{name}”, drawn on {on}.", label="CHART", note=f"Drawn {on}")
        if not words:
            raise NoPicture("No chart has been drawn yet. Ask for one first, or name a share or an index.")
        if re.search(r"\b(?:my|our)\b|\b(?:fit|histogram|residuals?|spectrum|sweep|backtest|simulation|data)\b", what, re.I):
            raise NoPicture("I have no saved chart by that name. Ask me to draw it first, then to show it.")
    _left(end)
    try:
        d = markets.look_up(rest, rng)
    except markets.NoData as e:
        raise NoPicture(f"I couldn't chart that: {_clean(e, 140)}. Try its full name or its ticker.") from None
    t, c = list(d["t"]), list(d["c"])
    if said == "this year":
        jan = dt.datetime(dt.date.today().year, 1, 1).timestamp()
        rows = [(a, b) for a, b in zip(t, c) if a >= jan]
        if len(rows) >= 3:
            t, c = [a for a, _ in rows], [b for _, b in rows]
        else:
            said = "the past year"                      # the first days of January
    if len(c) < 3:
        raise NoPicture("There isn't enough price history to draw. Try a longer period or another name.")
    name, points = _clean(d["name"], 60), d["symbol"] in markets.POINTS
    unit = markets.POINTS.get(d["symbol"], "")
    move = f"{c[-1] - c[0]:+.2f} points" if points else f"{(c[-1] / c[0] - 1) * 100:+.1f}%"
    image = _price_chart([(a - t[-1]) / 86400 for a in t], c, name, said,
                         f"days before {dt.datetime.fromtimestamp(t[-1]):%d %b %Y}", unit or _clean(d["currency"], 8) or "level")
    day = lambda i: f"{dt.datetime.fromtimestamp(t[i]).day} {dt.datetime.fromtimestamp(t[i]):%b %Y}"      # noqa: E731
    low, high = c.index(min(c)), c.index(max(c))
    age = markets._age(d)
    return _scene("chart", image, f"{name}, {said}", f"{_clean(markets.line(d), 160)}; {move} over {said}, from {_clean(d['source'], 40)}.",
                  label="CHART", note=f"{move} · {_clean(d['source'], 40)}" + (f" · {age}" if age else ""), cues=[name],
                  more=f"Low {markets.fmt(c[low])}{unit} on {day(low)}, high {markets.fmt(c[high])}{unit} on {day(high)}; "
                       f"it began at {markets.fmt(c[0])}{unit} on {day(0)}. Prices can be 15 minutes late.")


def _price_chart(x, y, name: str, said: str, xlabel: str, ylabel: str) -> bytes:
    """plugins/_plot at twice its size. Its scale is a module global, so a wall gets a copy of the module of its own."""
    global _wall_plot
    with _lock:
        if _wall_plot is None:
            import importlib.util
            spec = importlib.util.spec_from_file_location("jarvis_wall_plot", REPORTS.parent / "plugins" / "_plot.py")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
            mod.S = 4

            def save(canvas, out):
                from PIL import Image
                canvas.img.resize((mod.W * 2, mod.H * 2), Image.LANCZOS).save(out, "PNG")
                return out
            mod._Canvas.save = save
            _wall_plot = mod
        return _wall_plot.lines(io.BytesIO(), [(x, y, "")], title=f"{name} · {said}", xlabel=xlabel, ylabel=ylabel).getvalue()


_wall_plot = None


# ── places ────────────────────────────────────────────────────────────────────

_HOME = re.compile(r"(?:my |our |the )?(?:home|house|flat|place|home address|where (?:i|we) live)", re.I)


def _is_home(said: str) -> bool:
    """Said as "home", or as the address itself, which is then called home as well."""
    if _HOME.fullmatch(said.strip()):
        return True
    from plugins import travel_advisor as ta
    norm = lambda s: " ".join(re.findall(r"[^\W_]+", _fold(s)))         # noqa: E731
    a, b = norm(said), norm(ta.home())
    return bool(b) and (a == b or len(a) >= 8 and any(ch.isdigit() for ch in a) and (b.startswith(a) or a.startswith(b)))


def _place(said: str, end: float) -> dict:
    """{lat, lon, name, where, box, home} of a place. Never puts the home address in an answer or an error."""
    from plugins import travel_advisor as ta
    said = re.sub(r"^(?:the )?(?:map|location|position|whereabouts) of ", "", said.strip(" ?.,"), flags=re.I)
    if _is_home(said):
        address = ta.home()
        if not address:
            raise NoPicture("I don't know where home is. Tell me your home address once, then ask again.")
        g = ta.geocode(address)
        if not g:
            raise NoPicture("I couldn't place your home on the map just now. Try again when the internet is back.")
        return {"lat": g["lat"], "lon": g["lon"], "name": "Home", "where": "", "box": None, "home": True}
    if re.match(r"(?:my|our)\b", said, re.I) or _fold(said) in ("here", "there", "it", "where i am", ""):
        raise NoPicture("I need the name or address of the place. Home is the only one of your own places I know.")
    key = _fold(said)
    with _lock:
        hit = _places.get(key)
    if hit:
        return hit
    m = re.fullmatch(r"(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)", said)
    if m:
        return {"lat": max(-85.0, min(85.0, float(m[1]))), "lon": float(m[2]), "name": said, "where": "", "box": None, "home": False}
    _left(end)
    try:
        # Not ta.geocode: a country needs another zoom than a café, and only the full answer has its extent.
        rows = ta.http_json(ta.NOMINATIM, {"q": said, "format": "json", "limit": 1, "accept-language": "en"})
    except Exception as e:
        raise NoPicture("The map search didn't answer. Check the internet and try again.") from e
    if not rows:
        raise NoPicture(f"I couldn't find “{_clean(said, 60)}” on the map. Try adding the city or the country.")
    g = rows[0]
    parts = [_clean(x, 60) for x in str(g.get("display_name") or said).split(",")]
    box = None
    try:
        s, n, w, e = (float(x) for x in g["boundingbox"])
        box = (s, w, n, e) if n >= s and 0 <= e - w < 180 else None      # some span the whole globe
    except (KeyError, TypeError, ValueError):
        pass
    got = {"lat": float(g["lat"]), "lon": float(g["lon"]), "name": _clean(g.get("name") or parts[0] or said, 60),
           "where": ", ".join([p for p in parts[1:] if not re.search(r"\d", p)][-3:]), "box": box, "home": False}
    if not (abs(got["lat"]) <= 90 and abs(got["lon"]) <= 180):
        raise NoPicture("The map search gave a place that isn't on the map. Try another name.")
    with _lock:
        if len(_places) > 100:
            _places.clear()
        _places[key] = got
    return got


def _ends(what: str) -> tuple[str, str] | None:
    """("A", "B") from "A to B", "from A to B", "to B from A", "between A and B"."""
    s = re.sub(r"^(?:the |a )?(?:(?:fastest |quickest |best )?(?:map|route|directions?|way|road|drive|trip|journey)\b\s*(?:of |for )?)+", "", what,
               flags=re.I).strip()
    s = re.sub(r"^(?:how (?:do i|to) (?:get|go)|(?:the )?(?:route|way|directions)) ", "", s, flags=re.I)
    for pattern, swap in ((r"(?:from )?(.+?)\s+(?:to|→|->)\s+(.+)", False), (r"to (.+?) from (.+)", True), (r"between (.+?) and (.+)", False)):
        m = re.fullmatch(pattern, s, re.I)
        if m:
            return (m[2], m[1]) if swap else (m[1], m[2])
    return None


def _route(a: dict, b: dict, end: float) -> dict | None:
    """{line: [(lat, lon)], minutes, km} by road, or None: no road between them, or no answer."""
    from plugins import travel_advisor as ta
    try:
        _left(end)
        url = ta.OSRM.format(profile="driving", a_lon=a["lon"], a_lat=a["lat"], b_lon=b["lon"], b_lat=b["lat"])
        r = ta.http_json(url, {"overview": "simplified", "geometries": "geojson"})
        if r.get("code") != "Ok":
            return None
        r = r["routes"][0]
        line = [(float(lat), float(lon)) for lon, lat in r["geometry"]["coordinates"][:20000]]
        return {"line": line, "minutes": max(1, math.ceil(float(r["duration"]) / 60)), "km": float(r["distance"]) / 1000} if len(line) > 1 else None
    except Exception as e:
        print(f"[bigscreen_pictures] route: {type(e).__name__}")
        return None


def _duration(minutes: int) -> str:
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h" + (f" {minutes % 60} min" if minutes % 60 else "")


def _distance(km: float) -> str:
    return f"{km * 1000:.0f} m" if km < 1 else f"{km:.1f} km" if km < 20 else f"{km:,.0f} km"


def _map(what: str, end: float) -> dict:
    ends = _ends(what)
    if not ends:
        said = re.sub(r"^(?:(?:the|a) )?(?:(?:map|location)\b\s*(?:of |for )?|(?:route|directions|way) (?:to|of) )|^to ", "", what, flags=re.I).strip()
        said = re.sub(r"\s+(?:on (?:a|the) map|map|is)$", "", said, flags=re.I)
        if not said or _fold(said) in ("map", "the map", "a map"):
            raise NoPicture("A map of where? Name a place, or say from where to where.")
        p = _place(said, end)
        # The surroundings of the home, not its front door.
        zoom = 14 if p["home"] else 15
        image, whole = _draw_map([p], None, end, zoom)
        note = "Part of the map didn't load" if not whole else p["where"]
        where = f" in {p['where']}" if p["where"] else ""
        return _scene("map", image, p["name"], f"A map of {'home' if p['home'] else p['name'] + where}, from OpenStreetMap.", label="MAP", note=note,
                      credit=OSM_CREDIT, more="" if p["home"] else f"It is at {p['lat']:.3f}, {p['lon']:.3f}.", cues=[p["name"]])
    from plugins import travel_advisor as ta
    began = time.monotonic()
    a = _place(ends[0], end)
    if 0.05 < time.monotonic() - began < 1:             # Nominatim asks for one question a second
        time.sleep(min(1 - (time.monotonic() - began), max(0.0, end - time.monotonic() - 3)))
    b = _place(ends[1], end)
    direct = ta.haversine_km(a, b)
    if direct < 0.02:
        raise NoPicture("Those two are the same place. Name two different ones.")
    route = _route(a, b, end)
    image, whole = _draw_map([a, b], route["line"] if route else None, end)
    an, bn = ("home" if p["home"] else p["name"] for p in (a, b))
    if route:
        note = f"About {_duration(route['minutes'])} by car · {_distance(route['km'])}"
        say = f"The route from {an} to {bn}: {_distance(route['km'])}, about {_duration(route['minutes'])} by car without traffic."
        more = (f"In a straight line it is {_distance(direct)}. The route is from OSRM, the map from OpenStreetMap."
                + (f" By public transport it is roughly {_duration(ta.transit_minutes(route['minutes']))}, an estimate." if route["km"] < 60 else ""))
    else:
        note = f"{_distance(direct)} in a straight line · no road route"
        say = f"{an[0].upper() + an[1:]} and {bn} are {_distance(direct)} apart in a straight line; I couldn't get a road route between them."
        more = "The line on the map is straight, not a road. The map is from OpenStreetMap."
    return _scene("map", image, f"{a['name']} to {b['name'] if not b['home'] else 'home'}", say, label="ROUTE",
                  note=note + ("" if whole else " · part of the map didn't load"), more=more, credit=OSM_CREDIT, cues=[p["name"] for p in (a, b)])


# ── tiles ─────────────────────────────────────────────────────────────────────

def cache_dir() -> Path:
    """Beside the voice models, in the user's own app folder: no sync, and not in the way of the photo search."""
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Caches"
    else:
        root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return root / "MarkAssistant" / "map_tiles"


def _good_tile(data: bytes):
    from PIL import Image
    with Image.open(io.BytesIO(data), formats=("PNG",)) as im:
        if im.size != (TILE, TILE):
            raise ValueError("not a tile")
        return im.convert("RGB")


def _write(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _tile(z: int, x: int, y: int, end: float):
    """One tile as a picture, from disk while it is fresh, or None. An old one is better than a hole."""
    path = cache_dir() / f"{z}_{x}_{y}.tile"
    side = path.with_suffix(".json")
    old, about = None, {}
    try:
        old = _good_tile(path.read_bytes())
        about = json.loads(side.read_text(encoding="utf-8"))
        if time.time() < float(about["until"]):
            return old
    except Exception:
        about = about if isinstance(about, dict) else {}
    try:
        ask = {"If-None-Match": str(about["etag"])} if old is not None and about.get("etag") else None
        with _connections:
            status, head, body = _download(TILE_URL.format(z=z, x=x, y=y), TILE_HOSTS, MAX_TILE, end, headers=ask)
        if status == 304 and old is not None:
            im, body = old, None
        elif status == 200:
            im = _good_tile(body)
        else:
            return old
    except Exception as e:
        if not isinstance(e, NoPicture):
            print(f"[bigscreen_pictures] tile: {type(e).__name__}")
        return old
    try:
        m = re.search(r"max-age=(\d{1,9})", str(head.get("cache-control") or ""))
        keep = max(KEEP_S, min(int(m[1]) if m else 0, 90 * 86400))
        path.parent.mkdir(parents=True, exist_ok=True)
        if body is not None:
            _write(path, body)
        etag = str(head.get("etag") or about.get("etag") or "")[:200]
        _write(side, json.dumps({"etag": etag if etag.isprintable() else "", "until": time.time() + keep}).encode())
    except OSError as e:
        print(f"[bigscreen_pictures] tile not kept: {type(e).__name__}")
    return im


def _tidy() -> None:
    """Drop the oldest tiles once there are too many."""
    try:
        rows = sorted((p.stat().st_mtime, p) for p in cache_dir().glob("*.tile"))
        for _t, p in rows[:-KEEP_FILES * 3 // 4] if len(rows) > KEEP_FILES else ():
            p.unlink(missing_ok=True)
            p.with_suffix(".json").unlink(missing_ok=True)
    except OSError:
        pass


def _tiles(z: int, left: float, top: float, end: float) -> dict[tuple[int, int], object]:
    """The tiles under the view, by column and row, fetched by two threads."""
    n = 2 ** z
    x0, y0 = math.floor(left / TILE), math.floor(top / TILE)
    want = [(x, y) for y in range(y0, math.ceil((top + VIEW[1]) / TILE)) if 0 <= y < n
            for x in range(x0, math.ceil((left + VIEW[0]) / TILE))][:MAX_TILES]
    todo, got = deque(dict.fromkeys((x % n, y) for x, y in want)), {}       # a small world comes round again

    def work() -> None:
        while time.monotonic() < end:
            try:
                x, y = todo.popleft()
            except IndexError:
                return
            im = _tile(z, x, y, end)
            if im is not None:
                got[(x, y)] = im
    threads = [threading.Thread(target=work, daemon=True, name="map_tiles") for _ in range(CONNECTIONS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    done = {(x, y): im for x, y in want if (im := got.get((x % n, y))) is not None}
    if len(done) < len(want) * 0.6:
        raise NoPicture("The map pictures didn't load. Check the internet and try again in a minute.")
    return {k: done.get(k) for k in want}


# ── drawing the map ───────────────────────────────────────────────────────────

def _world(lat: float, lon: float, z: int) -> tuple[float, float]:
    """Web Mercator, in tile pixels."""
    size = TILE * 2 ** z
    s = math.sin(math.radians(max(-85.05, min(85.05, lat))))
    return (lon + 180) / 360 * size, (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * size


def _view(points: list[tuple[float, float]], zoom: int) -> tuple[int, float, float]:
    """(zoom, left, top) so that all points are in view with room for their labels, no closer than `zoom`."""
    for z in range(zoom, 1, -1):
        xy = [_world(lat, lon, z) for lat, lon in points]
        x0, x1, y0, y1 = min(x for x, _ in xy), max(x for x, _ in xy), min(y for _, y in xy), max(y for _, y in xy)
        if x1 - x0 <= VIEW[0] * 0.76 and y1 - y0 <= VIEW[1] * 0.66:
            break
    top = (y0 + y1) / 2 - VIEW[1] / 2
    return z, (x0 + x1) / 2 - VIEW[0] / 2, max(0.0, min(TILE * 2 ** z - VIEW[1], top))


def _darken(im):
    """The pale map as a night one: lightness turned over, hues kept (water stays blue), then pulled towards navy."""
    import numpy as np
    from PIL import Image
    a = np.asarray(im, np.float32) / 255
    light = (a @ np.array([0.299, 0.587, 0.114], np.float32))[..., None]
    a = np.clip(1 - 2 * light + a, 0, 1)
    grey = (a @ np.array([0.299, 0.587, 0.114], np.float32))[..., None]
    a = grey + (a - grey) * 0.62
    a += np.clip((light - 0.945) / 0.055, 0, 1) * 0.13  # side streets are white: lighter than the land by night too
    a = np.clip(a * 1.12, 0, 1) ** 0.86                 # the darkest end is crowded after turning: spread it
    low, high = np.array([3, 12, 30], np.float32), np.array([206, 226, 244], np.float32)
    a = low + a * (high - low)
    h, w = a.shape[:2]
    y, x = np.ogrid[-1:1:h * 1j, -1:1:w * 1j]
    a *= (1 - 0.30 * np.clip(x * x * 0.55 + y * y * 0.55 - 0.25, 0, 1))[..., None].astype(np.float32)
    return Image.fromarray(a.clip(0, 255).astype(np.uint8))


def _draw_map(places: list[dict], line, end: float, zoom: int = 16) -> tuple[bytes, bool]:
    """(PNG of 1600x900, whether every tile came). `line` is the road; without one two places get a dashed line."""
    from PIL import Image
    spots = [(p["lat"], p["lon"]) for p in places]
    if len(spots) == 2 and abs(spots[1][1] - spots[0][1]) > 180 and not line:       # the short way round, over the Pacific
        spots[1] = (spots[1][0], spots[1][1] + math.copysign(360, spots[0][1] - spots[1][1]))
    points = spots + list(line or [])
    if len(places) == 1 and places[0]["box"]:
        s, w, n, e = places[0]["box"]
        points = [(s, w), (n, e)]
    z, left, top = _view(points, zoom)
    if len(places) == 1:
        x, y = _world(*spots[0], z)
        if not (60 < x - left < VIEW[0] - 60 and 60 < y - top < VIEW[1] - 60):
            z, left, top = _view(spots, z)              # a country whose middle isn't where its box is
    tiles = _tiles(z, left, top, max(time.monotonic(), end - 1.0))          # a second to draw it
    base = Image.new("RGB", VIEW, (170, 211, 223) if z < 6 else (242, 239, 233))
    for (x, y), im in tiles.items():
        if im is not None:
            base.paste(im, (round(x * TILE - left), round(y * TILE - top)))
    base = _darken(base.resize(SIZE, Image.BICUBIC))
    k = SIZE[0] / VIEW[0]
    at = lambda lat, lon: tuple((v - o) * k for v, o in zip(_world(lat, lon, z), (left, top)))        # noqa: E731
    base = _marks(base, [at(*s) for s in spots], [p["name"] for p in places], [at(*p) for p in line] if line else None)
    out = io.BytesIO()
    base.save(out, "PNG", compress_level=3)
    threading.Thread(target=_tidy, daemon=True, name="map_tidy").start()
    return out.getvalue(), all(im is not None for im in tiles.values())


def _marks(base, spots, names, road):
    """Route, pins, names and the credit, drawn at twice the size for smooth edges."""
    from PIL import Image, ImageDraw, ImageFilter
    from plugins._plot import DATA, FIT, _font
    w, h = SIZE
    over = Image.new("RGBA", (w * 2, h * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    if len(spots) == 2:
        big = [(x * 2, y * 2) for x, y in (road or spots)]
        glow = Image.new("L", (w // 2, h // 2), 0)
        ImageDraw.Draw(glow).line([(x / 4, y / 4) for x, y in big], fill=150, width=9, joint="curve")
        glow = glow.filter(ImageFilter.GaussianBlur(6)).resize((w, h), Image.BICUBIC)
        base = Image.composite(Image.new("RGB", (w, h), DATA), base, glow)
        if road:
            for width, colour in ((22, (5, 20, 34, 255)), (12, DATA + (255,))):
                d.line(big, fill=colour, width=width, joint="curve")
                r = width / 2 - 1                       # round ends
                for x, y in (big[0], big[-1]):
                    d.ellipse([x - r, y - r, x + r, y + r], fill=colour)
        else:
            (x0, y0), (x1, y1) = big
            n = max(1, int(math.dist(*big) / 44))
            for i in range(n):
                a, b = i / n, (i + 0.55) / n
                d.line([x0 + (x1 - x0) * a, y0 + (y1 - y0) * a, x0 + (x1 - x0) * b, y0 + (y1 - y0) * b], fill=DATA + (255,), width=10)
    for i, (x, y) in enumerate(spots):
        colour = FIT if i == len(spots) - 1 else (235, 245, 255)
        d.ellipse([x * 2 - 46, y * 2 - 46, x * 2 + 46, y * 2 + 46], fill=colour + (60,))
        for r, c in ((25, (5, 12, 24)), (20, colour), (8, (5, 12, 24))):
            d.ellipse([x * 2 - r, y * 2 - r, x * 2 + r, y * 2 + r], fill=c + (255,))
    font, taken = _font(26), []
    for i, ((x, y), name) in enumerate(zip(spots, names)):
        name = _clean(name, 40)
        x0, y0, x1, y1 = d.textbbox((0, 0), name, font=font)
        bw, bh = x1 - x0 + 48, y1 - y0 + 36
        above, below = y * 2 - 62 - bh, y * 2 + 62
        order = (below, above) if len(spots) == 2 and y > spots[1 - i][1] else (above, below)       # away from the road
        bx = max(24, min(w * 2 - 24 - bw, x * 2 - bw / 2))
        for by in order:
            box = (bx, max(24, min(h * 2 - 24 - bh, by)), bx + bw, max(24, min(h * 2 - 24 - bh, by)) + bh)
            if not any(box[0] < t[2] and t[0] < box[2] and box[1] < t[3] and t[1] < box[3] for t in taken):
                break
        taken.append(box)
        d.rounded_rectangle(box, 18, fill=(6, 13, 25, 225), outline=(FIT if i == len(spots) - 1 else (150, 185, 215)) + (190,), width=3)
        d.text((box[0] + 24 - x0, box[1] + 18 - y0), name, font=font, fill=(240, 247, 255, 255))
    small = _font(14)
    tw = d.textlength(OSM_CREDIT, font=small)
    d.rounded_rectangle([w * 2 - tw - 56, h * 2 - 60, w * 2 - 16, h * 2 - 14], 10, fill=(6, 13, 25, 215))
    d.text((w * 2 - tw - 36, h * 2 - 54), OSM_CREDIT, font=small, fill=(215, 230, 242, 255))
    over = over.resize((w, h), Image.LANCZOS)
    base.paste(over, (0, 0), over)
    return base


# ── pages ─────────────────────────────────────────────────────────────────────

_ON_PAGE = re.compile(r"\b(page|p\.|figure|fig\.?|table|equation|eq\.?|formula)\s*(?:number |no\.? ?)?\(?([A-Z]?\.?\d{1,3}(?:\.\d{1,3})?[a-z]?)\)?(?!\w)", re.I)
_NUMBERS = {w: str(i) for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}


def _paper(name: str):
    """(paper, title, page to open at): the one being read, or one named that is on this computer."""
    from plugins import _paper_reader as reader, read_paper as rp
    name = re.sub(r"^(?:(?:of|in|from|the|that|this|a)(?:\s+|$))+|\s*\b(?:paper|article|pdf)$", "", name.strip(" ,."), flags=re.I).strip()
    if not name or _fold(name) in ("paper", "article", "it", "page", "pdf", "one", "we are reading", "we're reading", "i'm reading"):
        got = rp._current()
        if got is None:
            raise NoPicture("No paper is open. Say which one, or ask me to read one with you first.")
        with rp._lock:
            title, at = str(rp._now["rec"].get("title") or ""), rp._now["at"]
        return got, title or got.path.stem, got.parts[at].first if 0 <= at < len(got.parts) else 1
    rec, path = rp._wanted(name, None)
    if rec:
        from plugins import _paper_notes as notes
        rec = {**rec, **notes.record(rec)}
        path = path or rp._on_disk(rec)
    if path is None:
        raise NoPicture("I have no PDF of that paper here. Ask me to open it first, then to show the page." if rec else
                        "I don't know that paper. Use words from its title, or open it first.")
    key = (str(path), path.stat().st_mtime)
    with _lock:
        got = _papers.get(key)
    if got is None:
        got = reader.read(path)
        with _lock:
            _papers.clear()                             # one is enough: "and page 5?"
            _papers[key] = got
    return got, str((rec or {}).get("title") or "") or rp._title(got, path), 1


def _caption(paper, kind: str, number: str) -> tuple[int, str]:
    """(page, caption) of "figure 2": the line that begins with it, else the first page that mentions it, without a caption."""
    word = "tab(?:le|\\.)" if kind.startswith("tab") else "fig(?:ure|\\.)?"
    begins = re.compile(rf"{word}\s*{re.escape(number)}(?![\d\w])\s*([.:|—–\-])?", re.I)
    lines, best = paper.lines, None
    for i, x in enumerate(lines):
        m = begins.match(x.text.strip())
        if not m:
            continue
        text = [x.text.strip()]
        for y in lines[i + 1:i + 5]:
            if y.page != x.page or text[-1].endswith("."):
                break
            text.append(y.text.strip())
        if m[1]:
            return x.page, _clean(" ".join(text), 300)
        best = best or (x.page, "")                     # "Figure 2 shows" at the start of a line is a sentence about it
    if best:
        return best
    anywhere = re.compile(rf"\b{word}\s*{re.escape(number)}(?!\d)", re.I)
    return next(((x.page, "") for x in lines if anywhere.search(x.text)), (0, ""))


def _page(what: str, end: float) -> dict:
    from plugins import _paper_reader as reader
    what = re.sub(rf"\b(page|figure|fig|table|equation|eq|formula)\s+({'|'.join(_NUMBERS)})\b", lambda m: f"{m[1]} {_NUMBERS[m[2].lower()]}", what, flags=re.I)
    m = _ON_PAGE.search(what)
    rest = (what[:m.start()] + " " + what[m.end():]) if m else re.sub(r"\b(?:next |first |last )?page\b", " ", what, flags=re.I)
    try:
        paper, title, page = _paper(" ".join(rest.split()))
    except reader.NoText as e:
        raise NoPicture(f"I can't show that paper: {_clean(e)}.") from None
    _left(end)
    title, more, label = _clean(title), "", ""
    kind = m[1].lower() if m else "page"
    if kind.startswith(("eq", "form")):
        label = next((k for k in paper.equations if k.lower() == m[2].lower()), "")
        if not label:
            have = ", ".join(list(paper.equations)[:12])
            raise NoPicture(f"I can't find equation {m[2]} in it. " + (f"It has {have}." if have else "Its equations have no numbers; ask for a page instead."))
        page = paper.equations[label].page
        name, more = f"Equation {label}", _clean(reader.around_text(paper, label), 400)
    elif kind.startswith(("fig", "tab")):
        thing = "Table" if kind.startswith("tab") else "Figure"
        page, more = _caption(paper, kind, m[2])
        if not page:
            raise NoPicture(f"I can't find {thing.lower()} {m[2]} in it. Try a page number: it has {paper.pages} pages.")
        name = f"{thing} {m[2]}"
    else:
        if m:
            if not m[2].isdigit() or not 1 <= int(m[2]) <= paper.pages:
                raise NoPicture(f"There is no page {m[2]} in it: it has {paper.pages} pages.")
            page = int(m[2])
        elif re.search(r"\blast page\b", what, re.I):
            page = paper.pages
        name = f"Page {page}"
    if not more:
        abstract = next((p.text for p in paper.parts if p.title.lower().startswith("abstract")), "") if page == 1 else ""
        here = next((p.title for p in reversed(paper.parts) if p.first <= page <= p.last), "")
        more = _clean(re.split(r"(?<=[.!?])\s", " ".join(abstract.split()), maxsplit=1)[0], 300) if abstract else f"The section there is {_clean(here, 80)}." if here else ""
    image = reader.picture(paper, label, page)
    whole = name.startswith("Page")
    say = f"{name} of {paper.pages} in “{title}”." if whole else f"{name}, on page {page} of “{title}”."
    return _scene("page", image, title, say, label="PAPER",
                  note=name + ("" if whole else f" · page {page}") + f" of {paper.pages}", more=more, cues=[title, name])


# ── photos ────────────────────────────────────────────────────────────────────

_PERSONAL = re.compile(r"\b(?:my|mine|our|ours|me|myself|(?-i:us)|we|i(?= [a-z])|i'm|i've|selfies?|screenshots?|screen shots?|whiteboard|home|mum|mom|dad|mother|father|"
                       r"brother|sister|wife|husband|girlfriend|boyfriend|son|daughter|grandma|grandpa|friends?|family|colleagues?|yesterday|"
                       r"today|tonight|last (?:night|week|month|year|summer|winter)|this (?:morning|week)|camera roll|passport|receipt|invoice)\b", re.I)
_PROGRAMS = {"appdata", "application support", "site-packages", "dist-packages", "node_modules", "steamapps", "program files", "programdata",
             "__pycache__", "library", "venv", "assets", "icons", "resources", "markassistant"}


def _spaced(name: str) -> str:
    return _fold(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name))


def _inside(path: Path, roots: list[Path]) -> Path | None:
    """The path from its root (the user folder's own when it is in there, so that the account's name is no match)."""
    for r in (Path.home(), *roots):
        try:
            return path.relative_to(r)
        except ValueError:
            continue
    return None


def _own(words: list[str], end: float) -> list[dict]:
    """The user's pictures with all these words in the name, newest first, then those in a folder with them."""
    from plugins import file_finder as ff
    roots = ff.roots()

    def usable(r: dict, by_name: bool) -> bool:
        p = Path(r["path"])
        if r["isdir"] or p.suffix.lower() not in IMAGE_EXT or r["size"] < 4000:        # smaller is an icon
            return False
        rel = _inside(p, roots)
        if rel is None or any(x.lower() in _PROGRAMS or x.startswith(".") for x in rel.parts[:-1]):
            return False
        text = _spaced(p.stem if by_name else " ".join(rel.parts))
        return all(re.search(rf"(?<![^\W\d_]){re.escape(w)}", text) for w in words) and not ff.protected_reason(p)

    query = " ".join(words)
    rows = ff.search(query, kind="file", limit=400)
    if len(rows) >= 400:                                # the index stops there, in no order: ask for pictures only
        for ext in ("jpg", "jpeg", "png", "heic", "webp"):
            if time.monotonic() < end - 3:
                rows += ff.search(f". {query} {ext}", kind="file", limit=400)
    found = [r for r in rows if usable(r, True)]
    if not found and time.monotonic() < end - 3:
        found = [r for r in ff.search("", where=max(words, key=len), kind="file", limit=400) if usable(r, False)]
    return sorted({r["path"]: r for r in found}.values(), key=lambda r: -r["mtime"])


def _photo(what: str, private: bool, end: float) -> dict:
    from plugins import file_finder as ff
    words = _words(what)
    if not words:
        raise NoPicture("A picture of what? Use words from the file's name or its folder, or name a well-known subject.")
    personal = bool(_PERSONAL.search(what)) or bool(re.search(r"\.\w{2,4}$|_|\d{4,}", what)) or _is_home(what)
    if words[-1] in {e[1:] for e in IMAGE_EXT} and len(words) > 1:
        words = words[:-1]                              # "sunset.jpg"
    indexed = ff.index_age() is not None
    unread = ""
    try:
        for r in (_own(words, end) if indexed else [])[:6]:
            p, name = Path(r["path"]), _clean(Path(r["path"]).stem.replace("_", " "), 60) or "picture"
            try:
                if p.stat().st_size > MAX_FILE:
                    raise ValueError("too large")
                image = _fit(p)
            except Exception:
                unread = unread or f"“{name}” " + (f"is a {p.suffix[1:].upper()} file, which I can't open here; save it as JPEG and ask again"
                                                   if p.suffix.lower() in (".heic", ".heif") else "is damaged, missing or too large to show")
                _left(end)
                continue
            when = dt.datetime.fromtimestamp(r["mtime"])
            day = f"{when.day} {when:%B %Y}"
            # A file's name was in the question; its folder and date weren't, and others may be looking.
            more = f"The file is from {day}, in the folder {_clean(p.parent.name, 60)}." if private else ""
            if unread:
                more = f"A newer match can't be shown: {unread}. {more}".strip()
            return _scene("photo", image, name, f"Your own picture “{name}”, from this computer.", label="YOUR PICTURE",
                          note=day if private else "", more=more, cues=[name, *words])
    except NoPicture:
        raise
    except Exception as e:                              # a locked index is no reason not to look elsewhere
        print(f"[bigscreen_pictures] file search: {type(e).__name__}")
    if unread:
        raise NoPicture(f"I found it, but {unread}.")
    if personal:
        if not indexed:
            why = ff._ensure_index() or "ask again in a moment"
            raise NoPicture(why[0].upper() + why[1:] + ".")
        raise NoPicture("I found no picture of yours with those words in its name or folder. Try other words from the file's name.")
    return _wikipedia(" ".join(what.split()), words, end)


def _json(url: str, end: float, params=None) -> dict:
    try:
        status, _head, body = _download(url, WIKI_HOSTS, MAX_JSON, end, params=params, headers={"Accept": "application/json"})
        got = json.loads(body) if status == 200 else {}
        if status not in (200, 404):
            raise ValueError(status)
    except NoPicture:
        raise
    except Exception as e:
        raise NoPicture("I have no picture of my own of that, and Wikipedia didn't answer. Try again in a moment.") from e
    return got if isinstance(got, dict) else {}


def _wikipedia(what: str, words: list[str], end: float) -> dict:
    """The lead image of the article with these words in its title, or in a title that leads to it."""
    subject = re.sub(r"^(?:(?:a|an|the|some)\s+)?(?:(?:photo(?:graph)?|picture|pic|image)s?\s+(?:of\s+)?)?(?:(?:a|an|the)\s+)?", "", what, flags=re.I).strip() or what
    page = None
    for search in ("title", "page"):
        got = _json(f"https://en.wikipedia.org/w/rest.php/v1/search/{search}", end, {"q": subject[:120], "limit": 5})
        for p in got.get("pages") or []:
            if isinstance(p, dict) and p.get("key"):
                names = _fold(f"{p.get('title') or ''} {p.get('matched_title') or ''}")
                if all(re.search(rf"(?<![^\W_]){re.escape(w)}", names) for w in words):
                    page = p
                    break
        if page:
            break
    if not page:
        raise NoPicture(f"I found no picture of “{_clean(subject, 60)}”, neither of yours nor on Wikipedia. Try a more exact name.")
    d = _json("https://en.wikipedia.org/api/rest_v1/page/summary/" + quote(str(page["key"])[:250], safe=""), end)
    title = _clean(d.get("title") or page.get("title"), 80)
    if d.get("type") == "disambiguation":
        raise NoPicture(f"“{title}” can mean several things. Say which one, for example with its kind or place.")
    image = _lead_image(d, end)
    extract = re.split(r"(?<=[^\s.][a-z)\d][.!?])\s+(?=[A-Z])", _clean(d.get("extract"), 900))
    about = _clean(d.get("description"), 90)
    return _scene("photo", image, title, f"{title}" + (f" ({about})" if about else "") + ": the picture from its Wikipedia article.",
                  label="WIKIPEDIA", note=about, more=_clean(" ".join(extract[:3]), 500), credit=f"Wikipedia: {title}", cues=[title])


def _lead_image(d: dict, end: float) -> bytes:
    def part(key) -> dict:
        return d[key] if isinstance(d.get(key), dict) else {}
    thumb, full = str(part("thumbnail").get("source") or ""), str(part("originalimage").get("source") or "")
    width = part("originalimage").get("width")
    width = width if isinstance(width, int) else 0
    urls = []
    if full and width <= 1920 and not full.lower().endswith((".svg", ".tif", ".tiff", ".pdf")):
        urls.append(full)
    if "/thumb/" in thumb:                              # their servers scale it, to one of a few widths
        urls += [re.sub(r"/\d+px-(?=[^/]*$)", f"/{w}px-", thumb) for w in (1920, 1280) if w < width]
    urls.append(thumb)
    for url in dict.fromkeys(u for u in urls if u):
        if not _allowed(url, WIKI_IMAGE_HOSTS):
            continue
        try:
            status, _head, body = _download(url, WIKI_IMAGE_HOSTS, MAX_IMAGE, end)
            if status == 200:
                return _fit(io.BytesIO(body))
        except Exception as e:
            print(f"[bigscreen_pictures] lead image: {type(e).__name__}")
            _left(end)
    raise NoPicture("That Wikipedia article has no picture I can show. Try a related subject.")


# ── from the phone ────────────────────────────────────────────────────────────

def _phones(image: bytes) -> dict:
    return _scene("photo", image, "From your phone", "The picture from your phone.", label="YOUR PHONE")


def from_phone(raw: bytes) -> dict:
    """A picture put up with the phone's share menu or its remote. It is not kept."""
    try:
        return _phones(_fit(io.BytesIO(raw)))
    except Exception as e:
        print(f"[bigscreen_pictures] from the phone: {type(e).__name__}")
        return {"error": "That isn't a picture I can open"}


def _phone(end: float) -> dict:
    """The picture that just came from the phone, else its newest photo."""
    from core import phone_files
    from plugins import phone_control
    path = phone_files.just_arrived()
    if not _opens(path):
        old, info = {r["path"] for r in phone_files.arrived(30)}, phone_control.phone_info()
        if not info:
            raise NoPicture("Your phone isn't linked, and no picture came from it in the last few minutes.")
        if "photo_files" not in (info.get("abilities") or ()):
            raise NoPicture("The Jarvis app on the phone is too old for this. Update it first.")
        try:
            r = phone_control.phone("photo_files", {"count": 1}, max(1.0, _left(end) - 2))
        except NoPicture:
            raise
        except Exception:
            raise NoPicture("The phone didn't answer. Try again in a moment.") from None
        if not r.get("ok"):
            raise NoPicture(_clean(r.get("text")) or "The phone didn't send a picture.")
        path = ""
        while not path:
            _left(end)                                  # says so itself when the time is up
            time.sleep(0.2)
            path = next((r["path"] for r in phone_files.arrived(5) if r["path"] not in old and _opens(r["path"])), "")
    return _phones(_fit(path))


# ── which kind ────────────────────────────────────────────────────────────────

def _kind(what: str) -> str:
    """The kind of picture meant by the words alone."""
    s = what.lower()
    if _ON_PAGE.search(what) or re.search(r"\bpaper\b|\bthe page\b|\b(?:first|last|next) page\b", s) or \
            re.search(rf"\b(?:page|figure|equation|table) (?:{'|'.join(_NUMBERS)})\b", s):
        return "page"
    if re.search(r"\b(?:photo(?:graph)?|picture|pic|image|selfie|screenshot)s?\b", s):
        return "photo"
    if re.search(r"\b(?:map|route|directions?|where is|where's|way to|located)\b", s):
        return "map"
    if re.search(r"\b(?:charts?|graphs?|plots?|fit|histogram|residuals?|prices?|stocks?|shares?|spectrum|backtest)\b", s) or not s:
        return "chart"
    from plugins import markets
    rest, _rng, _said = _period(what)
    if markets._known(what) or markets._known(rest) or rest != what and not _PERSONAL.search(rest):
        return "chart"
    return "map" if _ends(what) or _HOME.fullmatch(s) else "photo"


def _find(kind: str, what: str, private: bool, end: float) -> dict:
    what = _plain(what)
    kind = str(kind or "").strip().lower()
    if kind == "phone":
        return _phone(end)
    kind = kind if kind in ("chart", "map", "page", "photo") else _kind(what)
    if kind == "map":
        what = re.sub(r"^where(?: is|'s| are) ", "", what, flags=re.I)
        return _map(what, end)
    return _chart(what, end) if kind == "chart" else _page(what, end) if kind == "page" else _photo(what, private, end)


def find(kind, what="", private=False) -> dict:
    """{"scene": {...}} or {"error": sentence}. `private`: nobody else is looking, so a photo's date and folder may be told.
    The work goes on a thread of its own, so that a service that hangs costs LIMIT seconds and no more."""
    box: dict = {}
    end = time.monotonic() + LIMIT

    def work() -> None:
        try:
            box["got"] = _find(kind, what, bool(private), end)
        except NoPicture as e:
            box["got"] = {"error": str(e)}
        except Exception as e:                          # its text may hold an address, so only its kind is logged
            print(f"[bigscreen_pictures] {type(e).__name__}")
            box["got"] = {"error": "Something went wrong while I looked for that picture. Try saying it another way."}
    t = threading.Thread(target=work, daemon=True, name="bigscreen_picture")
    t.start()
    t.join(LIMIT + 0.5)
    return box.get("got") or {"error": "That took too long, so I stopped. Try again in a moment."}
