"""
core/home/store.py — the home routines, saved in memory/home_routines.json (which device sync carries).

A routine:
    {
      "name": "goodnight",
      "steps": [step, ...]                 # core/home/steps.py dicts; "text" is what the user said
      "phrases": ["goodnight", ...]        # saying one of these runs it ("Jarvis, goodnight")
      "on": "" | "arrive" | "leave"        # run when the phone gets home / leaves home
      "at": "" | "23:30",  "days": [1..7]  # run at a time (1 = Monday)
      "enabled": true,
      "this_pc": true                      # only when it's about this computer (apps, its screen): stays here
                                           # with another computer as the hub
      "runs": 0, "last_run": 0.0, "last_source": "", "last_results": [...]
    }

Standard library only (runs on the hub too).
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from core.home import steps as S

PATH = Path(__file__).resolve().parents[2] / "memory" / "home_routines.json"
_lock = threading.RLock()

# What each starter routine does. AC steps run only when the phone is in the room (it is the IR blaster),
# so the presence-triggered ones leave them to the spoken version; see core/home/service.py.
TEMPLATES = {
    "home": {
        "phrases": ["i'm home", "im home", "i am home", "i'm back home", "home protocol"],
        "on": "arrive",
        "steps": ["AC on", "phone normal", "phone do not disturb off", "say welcome home",
                  "tell me anything important that came in while I was out"],
    },
    "goodnight": {
        "phrases": ["goodnight", "good night", "night night", "i'm going to sleep", "going to bed", "night protocol"],
        "on": "",
        "steps": ["AC to 26", "pause music", "phone on do not disturb", "lock the pc", "say goodnight"],
    },
    "leaving": {
        "phrases": ["i'm leaving", "im leaving", "i'm heading out", "i'm going out", "leaving protocol"],
        "on": "leave",
        "steps": ["AC off", "pause music", "lock the pc"],
    },
    "morning": {
        "phrases": ["good morning", "morning protocol", "i'm up", "i'm awake"],
        "on": "",
        "steps": ["AC off", "phone do not disturb off", "phone normal", "say good morning",
                  "give me my morning briefing"],
    },
}


def key(name: str) -> str:
    n = re.sub(r"\b(?:routine|protocol|scene|mode)s?\b", "", (name or "").lower())
    n = re.sub(r"[^a-z0-9 ]+", " ", n)
    n = " ".join(n.split())
    return {"im home": "home", "i m home": "home", "good night": "goodnight", "night": "goodnight",
            "leave": "leaving", "going out": "leaving", "good morning": "morning"}.get(n, n)


def load(path: Path | None = None) -> dict:
    p = path or PATH
    with _lock:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}


def save(d: dict, path: Path | None = None) -> None:
    p = path or PATH
    with _lock:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)


def make(name: str, step_texts, phrases=None, on: str = "", at: str = "", days=None) -> dict:
    k = key(name)
    return {
        "name": k,
        "steps": [S.parse(t) for t in S.split(step_texts)],
        "phrases": sorted({" ".join(str(p).lower().split()) for p in (phrases or [k]) if str(p).strip()}),
        "on": on if on in ("arrive", "leave") else "",
        "at": at or "",
        "days": list(days or [1, 2, 3, 4, 5, 6, 7]),
        "enabled": True,
        "created": time.time(),
        "runs": 0, "last_run": 0.0, "last_source": "", "last_results": [],
    }


def from_template(name: str) -> dict | None:
    k = key(name)
    t = TEMPLATES.get(k)
    if not t:
        return None
    return make(k, t["steps"], t["phrases"], t["on"])


def find(name: str, routines: dict) -> str | None:
    """A routine by name or by one of its phrases."""
    k = key(name)
    if not k:
        return None
    if k in routines:
        return k
    said = " ".join(str(name).lower().replace("’", "'").split()).strip(" .!?")
    for rk, r in routines.items():
        if said in (r.get("phrases") or []) or k in (r.get("phrases") or []):
            return rk
    hits = [rk for rk in routines if k in rk or rk in k]
    return hits[0] if len(hits) == 1 else None


def by_presence(event: str, routines: dict) -> list[str]:
    return [k for k, r in routines.items() if r.get("enabled", True) and r.get("on") == event]


def stays_here(name: str) -> bool:
    """A routine about this computer only, which the hub doesn't know."""
    routines = load()
    k = key(name)
    if k not in routines:
        k = next((rk for rk, r in routines.items() if k and k in (r.get("phrases") or [])), "")
    return bool(k and routines[k].get("this_pc"))
