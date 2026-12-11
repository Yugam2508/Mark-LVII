"""
plugins/home_scenes.py — save how the room looks right now as a scene, and bring it back with one phrase.

    "Save this as movie night"                  action=save name="movie night"
    "Save the lights and the AC as reading"     action=save name=reading with_ac=true
    "Movie night" / "scene movie night"         action=apply name="movie night"
    "What scenes do I have?"                    action=list
    "What's in movie night?"                    action=show name="movie night"
    "Delete the reading scene"                  action=delete name=reading

A snapshot records every light (on/off, brightness, colour or colour temperature), and with
`include=all` also switches, fans and media players, from Home Assistant. `with_ac` adds the AC's
current setpoint (or off), which is sent through the phone's IR blaster like any AC command.

Home Assistant has its own scenes, made in its UI; `home_assistant action=scene` runs those, and
looks here first, so "scene movie night" in a home routine works for either kind.

Scenes are kept in memory/home_scenes.json, which device sync shares between your PCs.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from core import outcome

NAMESPACE = "home_scenes"
DOMAINS_LIGHTS = ("light",)
DOMAINS_ALL = ("light", "switch", "fan", "media_player", "input_boolean", "humidifier")
_lock = threading.Lock()
PATH: Path | None = None


def _path() -> Path:
    if PATH:
        return PATH
    try:
        from memory.memory_manager import get_base_dir
        return get_base_dir() / "memory" / "home_scenes.json"
    except Exception:
        return Path(__file__).resolve().parent.parent / "memory" / "home_scenes.json"


def load() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(d: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def key(name: str) -> str:
    n = re.sub(r"[^a-z0-9 ]+", " ", str(name or "").lower())
    n = re.sub(r"\b(scene|mode|the)\b", " ", n)
    return " ".join(n.split())


def find(name: str, scenes: dict | None = None) -> str | None:
    scenes = load() if scenes is None else scenes
    k = key(name)
    if not k:
        return None
    if k in scenes:
        return k
    hits = [s for s in scenes if k in s or s in k]
    return hits[0] if len(hits) == 1 else None


def snapshot(states: list[dict], domains: tuple[str, ...]) -> dict:
    """HA states -> {entity_id: what to restore}."""
    out = {}
    for s in states:
        eid = s.get("entity_id", "")
        d = eid.split(".")[0]
        if d not in domains or s.get("state") not in ("on", "off", "playing", "paused", "idle"):
            continue
        a = s.get("attributes", {}) or {}
        on = s.get("state") in ("on", "playing")
        e = {"on": on, "name": a.get("friendly_name") or eid}
        if d == "light" and on:
            if a.get("brightness") is not None:
                e["brightness"] = int(a["brightness"])
            mode = a.get("color_mode")
            if mode == "color_temp" and a.get("color_temp_kelvin"):
                e["color_temp_kelvin"] = int(a["color_temp_kelvin"])
            elif a.get("rgb_color") and mode not in ("color_temp", "brightness", "onoff"):
                e["rgb_color"] = list(a["rgb_color"])
        if d == "fan" and on and a.get("percentage") is not None:
            e["percentage"] = int(a["percentage"])
        out[eid] = e
    return out


def calls(scene: dict) -> list[tuple[str, str, dict]]:
    """A saved scene -> Home Assistant service calls, (domain, service, data)."""
    out = []
    for eid, e in (scene.get("entities") or {}).items():
        d = eid.split(".")[0]
        if not e.get("on"):
            out.append(("homeassistant", "turn_off", {"entity_id": eid}))
            continue
        data = {"entity_id": eid}
        if d == "light":
            for k in ("brightness", "color_temp_kelvin", "rgb_color"):
                if k in e:
                    data[k] = e[k]
            out.append(("light", "turn_on", data))
        elif d == "fan" and "percentage" in e:
            data["percentage"] = e["percentage"]
            out.append(("fan", "turn_on", data))
        else:
            out.append(("homeassistant", "turn_on", data))
    return out


def apply(name: str) -> str:
    k = find(name)
    if not k:
        return outcome.failed("home scene", f"no saved scene called '{name}'")
    sc = load()[k]
    errors, n = [], 0
    if sc.get("entities"):
        from plugins.home_assistant import _call
        for dom, svc, data in calls(sc):
            try:
                _call(dom, svc, data)
                n += 1
            except Exception as e:
                errors.append(f"{data['entity_id']}: {str(e)[:60]}")
    ac = sc.get("ac")
    ac_r = ""
    if ac:
        from plugins import aircon
        ac_r = aircon.send(ac)
        if outcome.is_problem(ac_r) and "status=unverified" not in ac_r:
            errors.append("AC: not sent")
    with _lock:
        d = load()
        if k in d:
            d[k]["used"] = time.time()
            _save(d)
    if errors and not n:
        return outcome.failed("home scene", "; ".join(errors[:3]), scene=k)
    return outcome.done("home scene", scene=k, devices=n, ac=ac or "unchanged",
                        problems="; ".join(errors[:3]) or "none")


def _save_scene(p, player) -> str:
    name = key(p.get("name") or "")
    if not name:
        return outcome.ask("save scene", "What should I call this scene?")
    domains = DOMAINS_ALL if str(p.get("include") or "").lower() in ("all", "everything") else DOMAINS_LIGHTS
    ents: dict = {}
    try:
        from plugins.home_assistant import _api, _cfg
        if all(_cfg()):
            ents = snapshot(_api("GET", "/states") or [], domains)
    except Exception as e:
        if not p.get("with_ac"):
            return outcome.failed("save scene", str(e)[:160])
    ac = None
    if p.get("with_ac") in (True, "true", "yes", 1):
        from core.home import ac_state
        st = ac_state.state()
        ac = "off" if st.get("power") == "off" else (f"temp_{st['setpoint']}" if st.get("setpoint") else "on")
    if not ents and not ac:
        return outcome.failed("save scene", "nothing to save: Home Assistant isn't set up or has no lights")
    with _lock:
        d = load()
        d[name] = {"entities": ents, "ac": ac, "include": "all" if domains == DOMAINS_ALL else "lights",
                   "saved": time.time()}
        _save(d)
    on = sum(1 for e in ents.values() if e.get("on"))
    return outcome.done("scene saved", name=name, devices=len(ents), on=on, ac=ac or "not included")


def _list(p, player) -> str:
    d = load()
    lines = [f"{k}: {len(v.get('entities') or {})} devices" + (f", AC {v['ac']}" if v.get("ac") else "")
             for k, v in sorted(d.items())]
    return outcome.done("scenes", items="; ".join(lines) or "none")


def _show(p, player) -> str:
    k = find(p.get("name") or "")
    if not k:
        return outcome.ask("show scene", "Which scene?")
    sc = load()[k]
    lines = []
    for e in (sc.get("entities") or {}).values():
        extra = ""
        if e.get("brightness") is not None:
            extra += f" {round(e['brightness'] / 255 * 100)}%"
        if e.get("color_temp_kelvin"):
            extra += f" {e['color_temp_kelvin']}K"
        if e.get("rgb_color"):
            extra += " rgb" + str(tuple(e["rgb_color"]))
        lines.append(f"{e.get('name')}: {'on' if e.get('on') else 'off'}{extra}")
    if sc.get("ac"):
        lines.append(f"AC: {sc['ac']}")
    text = "\n".join(lines)
    if player:
        try:
            player.show_content(f"SCENE — {k.upper()}", text)
        except Exception:
            pass
    return outcome.done("scene", name=k) + "\n" + outcome.untrusted("home", text)


def _delete(p, player) -> str:
    k = find(p.get("name") or "")
    if not k:
        return outcome.ask("delete scene", "Which scene?")
    with _lock:
        d = load()
        d.pop(k, None)
        _save(d)
    return outcome.done("scene deleted", name=k)


PLUGIN = {
    "name": "home_scenes",
    "description": (
        "Snapshot scenes: save how the lights (and optionally switches, fans and the AC) are right now under a "
        "name ('save this as movie night'), bring it back ('movie night'), list, show or delete saved scenes. "
        "Use home_assistant for single devices."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["save", "apply", "list", "show", "delete"]},
            "name": {"type": "STRING", "description": "Scene name"},
            "include": {"type": "STRING", "description": "save: 'lights' (default) or 'all'"},
            "with_ac": {"type": "BOOLEAN", "description": "save: include the AC's current setting"},
        },
        "required": ["action"],
    },
}

_ACTIONS = {"save": _save_scene, "apply": lambda p, pl: apply(p.get("name") or ""), "list": _list,
            "show": _show, "delete": _delete}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").lower()
    h = _ACTIONS.get(action)
    if h is None:
        return outcome.failed("home_scenes", f"unknown action {action}")
    try:
        return h(p, player)
    except Exception as e:
        return outcome.failed(f"home_scenes {action}", str(e)[:160])
