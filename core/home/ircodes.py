"""
core/home/ircodes.py — read a whole remote at once, in whatever form its codes are published.

    parse(text, ac=True) -> Remote(codes={"off": "38000,…", "temp_24": …}, skipped=["heat_30: …"], source="…")
    fetch(url)           -> the text behind a GitHub link

The phone's IR blaster can send but not learn, so codes come from someone who recorded the same remote.
What people publish, and what is understood here:

    SmartIR (.json)       Home Assistant's air conditioner files: one file per model with every temperature.
                          The best source for an AC. Codes are Broadlink base64, Pronto or raw timings.
    Flipper Zero (.ir)    remotes recorded with a Flipper: "raw" timings, or a protocol with address and
                          command (NEC, NECext, Samsung32 and SIRC are worked out here; others are listed as skipped)
    lines                 "off: 0000 006D …" or "temp_24 = 38000,9000,4500,…", one per line
    JSON                  {"off": "0000 006D …", "temp_24": "38000,…"}
    one code              Pronto hex, raw or Broadlink base64 with no name (saved under the name you give)

An air conditioner's names are turned into the ones Jarvis uses: "Cool 24" and "24°C" become temp_24,
"Dh" and "dry" become dry, "Power off" becomes off. An AC remote sends its whole state each time, so when
a file has temperatures but no "on", the one nearest 25° is also saved as "on".

Nothing is guessed: a code that can't be read is left out and named. Standard library, apart from fetch().
"""
from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass, field

MAX_TEXT = 600_000
MAX_CODES = 400
MAX_TIMINGS = 1500
BROADLINK_US = 8192 / 269          # one Broadlink tick in microseconds
TEMPS = range(16, 33)
_PRONTO = re.compile(r"^0000( [0-9A-Fa-f]{4}){5,}$")
_RAW = re.compile(r"^\d{5}([ ,]+\d{1,6}){2,}$")
HOSTS = ("raw.githubusercontent.com", "gist.githubusercontent.com")


@dataclass
class Remote:
    codes: dict = field(default_factory=dict)
    skipped: list = field(default_factory=list)
    source: str = ""


class NotUnderstood(ValueError):
    """The text isn't in a form known here."""


# ── single codes ─────────────────────────────────────────────────────────────

def raw(freq, timings) -> str:
    """The app's raw form: "38000,9000,4500,…" (carrier Hz, then microseconds on, off, on…)."""
    t = [abs(int(round(float(x)))) for x in timings]
    if not 15_000 <= int(freq) <= 80_000:
        raise ValueError(f"carrier {freq} Hz is out of range")
    if len(t) < 6 or len(t) > MAX_TIMINGS or any(x <= 0 for x in t):
        raise ValueError("the timings look wrong")
    if sum(t) > 2_000_000:
        raise ValueError("longer than two seconds")
    return ",".join(map(str, [int(freq), *t]))


def broadlink(b64: str) -> str:
    """A Broadlink base64 packet → raw. They carry no carrier; every IR one is played at 38 kHz."""
    try:
        d = base64.b64decode("".join(b64.split()), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("not a Broadlink code") from None
    if len(d) < 8 or d[0] != 0x26:
        raise ValueError("a radio (RF) code, not infrared" if d[:1] in (b"\xb2", b"\xd7") else "not a Broadlink IR code")
    body, out, i = d[4:4 + int.from_bytes(d[2:4], "little")], [], 0
    while i < len(body):
        v = body[i]
        i += 1
        if v == 0:                              # longer than a byte: the next two hold it
            if i + 2 > len(body):
                break
            v = int.from_bytes(body[i:i + 2], "big")
            i += 2
        if v == 0:
            break                               # padding
        out.append(v * BROADLINK_US)
    return raw(38000, out)


def one(text) -> str:
    """Any single code as text → what aircon and ir_remote store. ValueError when it isn't one."""
    if isinstance(text, (list, tuple)):         # SmartIR "Raw": [9000, -4500, …]
        return raw(38000, text)
    t = re.sub(r"\s+", " ", str(text or "").strip().strip("\"',;").strip())
    if _PRONTO.match(t):
        return t
    if _RAW.match(t):
        n = [int(x) for x in re.split(r"[ ,]+", t)]
        return raw(n[0], n[1:])
    if t.startswith("b64:"):
        t = t[4:]
    if re.fullmatch(r"[A-Za-z0-9+/ ]{16,}={0,2}", t):
        return broadlink(t)
    if re.match(r"^\[?\s*[+-]?\d+(\s*,\s*[+-]?\d+){5,}\s*\]?$", t):
        return raw(38000, re.findall(r"\d+", t))
    raise ValueError("not a code I can read")


# ── protocols (Flipper "parsed" signals) ─────────────────────────────────────

def _bits(value: int, n: int) -> list[int]:
    return [(value >> i) & 1 for i in range(n)]             # least significant first, as NEC and Sony send


def _distance(head: tuple, bits: list[int]) -> list[int]:
    out = [*head]
    for b in bits:
        out += [560, 1690 if b else 560]
    return out + [560]


def protocol(name: str, address: list[int], command: list[int]) -> str:
    n = name.upper()
    a, c = address + [0] * 4, command + [0] * 4
    if n == "NEC":
        v = [a[0], a[0] ^ 0xFF, c[0], c[0] ^ 0xFF]
        return raw(38000, _distance((9000, 4500), [b for x in v for b in _bits(x, 8)]))
    if n == "NECEXT":
        return raw(38000, _distance((9000, 4500), [b for x in (a[0], a[1], c[0], c[1]) for b in _bits(x, 8)]))
    if n == "SAMSUNG32":
        v = [a[0], a[0], c[0], c[0] ^ 0xFF]
        return raw(38000, _distance((4500, 4500), [b for x in v for b in _bits(x, 8)]))
    if n in ("SIRC", "SIRC15", "SIRC20"):
        size = {"SIRC": 5, "SIRC15": 8, "SIRC20": 13}[n]
        frame = [2400]
        for b in _bits(c[0], 7) + _bits(a[0] | a[1] << 8, size):
            frame += [600, 1200 if b else 600]
        out: list[int] = []
        for i in range(3):                                   # Sony devices want it three times, 45 ms apart
            out += frame + ([45_000 - sum(frame)] if i < 2 else [])
        return raw(40000, out)
    raise ValueError(f"the {name} protocol isn't worked out here")


# ── names ────────────────────────────────────────────────────────────────────

def slug(name) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower().replace("°c", "").replace("°", "")).strip("_")[:40]


_AC_NAMES = {"power_off": "off", "turn_off": "off", "power_on": "on", "turn_on": "on", "dh": "dry",
             "dehumidify": "dry", "dehum": "dry", "fan_only": "fan", "cool_hi": "cool", "heat_hi": "heat",
             "power_toggle": "power", "on_off": "power", "onoff": "power"}


def ac_name(name) -> str:
    """How an AC code is called here. "Cool_lo" is 23° in every Flipper AC file (its documentation says so)."""
    s = slug(name)
    if s in ("cool_lo", "heat_lo"):
        return "temp_23" if s == "cool_lo" else "heat_23"
    if s in _AC_NAMES:
        return _AC_NAMES[s]
    m = re.fullmatch(r"(?:ac_)?(?:on_)?(?:(?:cool|temp|set|cool_auto|cool_temp|set_temp|temperature)_?)?(\d{2})_?c?(?:_auto)?", s)
    if m and int(m.group(1)) in TEMPS:
        return f"temp_{m.group(1)}"
    return s


# ── whole files ──────────────────────────────────────────────────────────────

def _add(r: Remote, name: str, make) -> None:
    if not name:
        return
    try:
        code = make()
    except (ValueError, TypeError) as e:
        r.skipped.append(f"{name}: {e}"[:140])
        return
    if name in r.codes and r.codes[name] != code:
        i = 2
        while f"{name}_{i}" in r.codes:
            i += 1
        name = f"{name}_{i}"
    if len(r.codes) < MAX_CODES:
        r.codes[name] = code


def _flipper(text: str, r: Remote, name_of) -> None:
    r.source = "Flipper Zero file"
    blocks, cur = [], {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        k, _, v = line.partition(":")
        k, v = k.strip().lower(), v.strip()
        if k == "name":
            cur = {}
            blocks.append(cur)
        cur[k] = v
    for b in blocks:
        if b.get("type") == "raw":
            _add(r, name_of(b["name"]), lambda b=b: raw(int(b.get("frequency") or 38000), b.get("data", "").split()))
        else:
            hexes = lambda s: [int(x, 16) for x in s.split()]        # noqa: E731
            _add(r, name_of(b["name"]), lambda b=b: protocol(b.get("protocol", "?"), hexes(b.get("address", "")),
                                                             hexes(b.get("command", ""))))


def _first(node, prefer=("auto", "automatic", "level1", "low", "off", "stop")):
    """SmartIR nests fan speed and swing between the mode and the temperature: take "auto", else the first."""
    for k in prefer:
        for have in node:
            if str(have).lower() == k:
                return node[have]
    return next(iter(node.values()))


def _smartir(d: dict, r: Remote) -> None:
    models = ", ".join(map(str, d.get("supportedModels") or []))[:120]
    r.source = f"SmartIR file for {d.get('manufacturer') or 'an air conditioner'}" + (f" ({models})" if models else "")
    cmds = d["commands"]
    for simple in ("off", "on"):
        if isinstance(cmds.get(simple), (str, list)):
            _add(r, simple, lambda s=simple: one(cmds[s]))
    if str(d.get("temperatureUnit") or d.get("unit") or "C").upper().startswith("F"):
        r.skipped.append("temperatures: this file is in Fahrenheit")
        return

    def temps(node):
        for _ in range(4):
            if not isinstance(node, dict) or not node:
                return {}
            if all(re.fullmatch(r"\d{2}(\.\d+)?", str(k)) for k in node):
                return {int(float(k)): v for k, v in node.items() if float(k) == int(float(k))}
            node = _first(node)
        return {}
    for mode, node in cmds.items():
        m = str(mode).lower()
        if m in ("off", "on") or not isinstance(node, dict):
            continue
        got = {t: v for t, v in temps(node).items() if t in TEMPS}
        if m == "cool":
            for t, v in sorted(got.items()):
                _add(r, f"temp_{t}", lambda v=v: one(v))
        elif got and m in ("dry", "fan_only", "fan"):
            mid = min(got, key=lambda t: abs(t - 25))
            _add(r, "dry" if m == "dry" else "fan", lambda v=got[mid]: one(v))


def parse(text: str, ac: bool = True, name: str = "") -> Remote:
    """A pasted or loaded remote. Raises NotUnderstood when nothing in it is a code."""
    text = str(text or "").replace("\ufeff", "").strip()
    if len(text) > MAX_TEXT:
        raise NotUnderstood("that is too long to be one remote")
    r = Remote()
    name_of = ac_name if ac else slug
    data = None
    if text[:1] in "{[":
        try:
            data = json.loads(text)
        except ValueError:
            data = None
    if re.search(r"^\s*(Filetype:\s*IR|name:)", text, re.I | re.M) and re.search(r"^\s*type:\s*(raw|parsed)", text, re.I | re.M):
        _flipper(text, r, name_of)
    elif isinstance(data, dict) and isinstance(data.get("commands"), dict):
        if not ac:
            r.source = "SmartIR file"
            for k, v in data["commands"].items():
                if isinstance(v, (str, list)):
                    _add(r, slug(k), lambda v=v: one(v))
        else:
            _smartir(data, r)
    elif isinstance(data, dict):
        r.source = "list of codes"
        for k, v in data.items():
            _add(r, name_of(k), lambda v=v: one(v))
    else:
        try:
            r.codes[name_of(name) or "code"] = one(text)
            r.source = "one code"
        except ValueError:
            r.source = "list of codes"
            for line in text.splitlines():
                m = re.match(r"^\s*[\"']?([A-Za-z0-9][\w °+.-]{0,38}?)[\"']?\s*[:=]\s*(.{12,})$", line)
                if m:
                    _add(r, name_of(m.group(1)), lambda m=m: one(m.group(2)))
    if ac and "on" not in r.codes:
        have = [int(k[5:]) for k in r.codes if re.fullmatch(r"temp_\d{2}", k)]
        if have:
            r.codes["on"] = r.codes[f"temp_{min(have, key=lambda t: (abs(t - 25), t))}"]
    if not r.codes:
        raise NotUnderstood("I found no code I can read in that" + (f" ({r.skipped[0]})" if r.skipped else ""))
    return r


def fetch(url: str) -> str:
    """The file behind a GitHub link. Only GitHub: that is where these files are, and a pasted link must not
    be able to make this computer open anything else on the network."""
    from urllib.parse import urlsplit
    u = urlsplit(str(url or "").strip())
    host, path = (u.hostname or "").lower(), u.path
    if u.scheme == "https" and host == "github.com":
        m = re.match(r"^/([\w.-]+)/([\w.-]+)/(?:blob|raw)/(.+)$", path)
        if not m:
            raise NotUnderstood("open the file itself on GitHub and copy that link, not the folder's")
        host, path = HOSTS[0], "/" + "/".join(m.groups())
    if u.scheme != "https" or host not in HOSTS or u.port not in (None, 443):
        raise NotUnderstood("only links to a file on GitHub work here; otherwise paste the file's text")
    import requests
    with requests.get(f"https://{host}{path}", timeout=(4, 10), allow_redirects=False, stream=True) as r:
        if r.status_code != 200:
            raise NotUnderstood(f"GitHub answered {r.status_code} for that link")
        data = r.raw.read(MAX_TEXT + 1, decode_content=True)
    if len(data) > MAX_TEXT:
        raise NotUnderstood("that file is too long to be one remote")
    return data.decode("utf-8", "replace")


def is_link(text: str) -> bool:
    return bool(re.fullmatch(r"https?://\S+", str(text or "").strip()))


def read(text: str, ac: bool = True, name: str = "") -> Remote:
    """parse(), following a link first."""
    return parse(fetch(text) if is_link(text) else text, ac=ac, name=name)
