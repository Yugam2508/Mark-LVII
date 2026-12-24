"""
plugins/home_routines.py — "I'm home", "goodnight", "I'm leaving": one phrase, the whole house.

    "Jarvis, goodnight" / "I'm home" / "I'm leaving" / "good morning"   action=run name=…
    "What does goodnight do?"                                              action=show
    "Add 'phone alarm 7:30' to goodnight"                                  action=add_step
    "Take the AC out of the leaving routine"                               action=remove_step
    "Make a movie routine: lights off, AC to 24, phone silent"             action=create
    "Run goodnight at 23:30 on weeknights" / "stop running it at night"    action=set_time
    "Run 'home' when I get home" / "don't run leaving automatically"       action=set_trigger
    "Am I home?" / "what ran last?"                                        action=status
    "Make the Echo say dinner's ready"                                     action=echo
    "Set up Alexa" / "give me the home key"                                action=setup

How it differs from protocols (plugins/protocols.py): a protocol hands its steps to the model; a home
routine does the usual home steps itself — AC, phone, PC, lights, music, the Echo — so it also works at
23:30 with nobody talking to Jarvis, when the phone leaves home, or when Alexa asks. Steps it doesn't know
are still handed to Jarvis. The engine is core/home (built to move to the Raspberry Pi hub later).
"""
from __future__ import annotations

import re

from core import outcome
from core.home import link, service, store
from core.home import steps as S

NAMESPACE = service.NAMESPACE


def _days(value) -> list[int]:
    v = str(value or "").strip().lower()
    named = {"": [1, 2, 3, 4, 5, 6, 7], "daily": [1, 2, 3, 4, 5, 6, 7], "every day": [1, 2, 3, 4, 5, 6, 7],
             "weekdays": [1, 2, 3, 4, 5], "weeknights": [1, 2, 3, 4, 5], "school nights": [7, 1, 2, 3, 4],
             "weekends": [6, 7], "weekend": [6, 7]}
    if v in named:
        return named[v]
    names = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    got = sorted({i + 1 for i, n in enumerate(names) if re.search(rf"\b{n}", v)})
    if got:
        return got
    from core.routines import rules as R
    return R.parse_days(value)


def _show(player, title: str, r: dict) -> None:
    lines = [f"{i}. {S.describe(s)}" for i, s in enumerate(r.get("steps") or [], 1)]
    trig = []
    if r.get("phrases"):
        trig.append("say: " + ", ".join(f"“{p}”" for p in r["phrases"][:5]))
    if r.get("at"):
        trig.append(f"at {r['at']} (days {','.join(map(str, r.get('days') or []))})")
    if r.get("on"):
        trig.append({"arrive": "when the phone gets home", "leave": "when the phone leaves home"}[r["on"]])
    text = "\n".join(lines + ["", "Runs " + "; ".join(trig)] if trig else lines)
    try:
        if player is not None:
            player.show_content(title, text)
        else:
            from core import addons
            addons.show(title, text)
    except Exception:
        pass


def _listing(routines: dict, starters: bool = True) -> str:
    rows = []
    for k, r in routines.items():
        bits = [f"{len(r.get('steps') or [])} steps"]
        if r.get("at"):
            bits.append(f"at {r['at']}")
        if r.get("on"):
            bits.append(f"on {r['on']}")
        if not r.get("enabled", True):
            bits.append("off")
        rows.append(f"{k}: " + ", ".join(bits))
    unused = [k for k in store.TEMPLATES if k not in routines] if starters else []
    if unused:
        rows.append("ready to use (not customised yet): " + ", ".join(unused))
    return "\n".join(rows)


PLUGIN = {
    "name": "home_routines",
    "description": (
        "Home routines: one phrase runs several home actions (AC, phone do-not-disturb/ringer/alarm, lock the PC, "
        "music, lights and scenes, the Amazon Echo). Use action=run whenever the user says 'I'm home', "
        "'goodnight', 'I'm leaving', 'good morning' or names a home routine; starter routines home, goodnight, "
        "leaving and morning always exist. create/add_step take steps in the user's words separated by ';'. "
        "set_time runs one at a time of day (at='23:30', days='weekdays'); set_trigger runs one when the phone "
        "arrives home or leaves (on='arrive'|'leave'|'none'). status says whether the user is home and what "
        "ran last. echo makes the Echo speak. setup explains Alexa and webhook setup. After run, say in one "
        "short sentence that it's done or what didn't work."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["run", "cancel", "list", "show", "create", "add_step",
                                                  "remove_step", "delete", "set_time", "set_trigger",
                                                  "enable", "disable", "status", "echo", "setup", "reset"]},
            "name": {"type": "STRING", "description": "The routine, e.g. 'goodnight', 'home', 'leaving', 'movie'"},
            "steps": {"type": "STRING", "description": "For create/add_step: steps separated by ';'"},
            "step": {"type": "STRING", "description": "For remove_step: the step's number or words"},
            "phrases": {"type": "STRING", "description": "For create: extra phrases that run it, separated by ';'"},
            "at": {"type": "STRING", "description": "For set_time: HH:MM, 24-hour; empty to stop the timed run"},
            "days": {"type": "STRING", "description": "For set_time: 'daily', 'weekdays', 'weekends' or 'mon,wed'"},
            "on": {"type": "STRING", "enum": ["arrive", "leave", "none"], "description": "For set_trigger"},
            "text": {"type": "STRING", "description": "For echo: what the Echo should say"},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Home routines (I'm home, goodnight, leaving): AC, phone, PC, lights, Echo in one phrase.",
}


def _test(values: dict) -> tuple[bool, str]:
    from core.home import alexa as A
    token, device = str(values.get("vm_token") or ""), str(values.get("vm_device") or "")
    if not token:
        return True, "Nothing to test yet: Voice Monkey is optional (it lets the Echo speak for Jarvis)."
    out = A.announce("Jarvis is connected to this Echo.", token, device)
    return ("failed" not in out.split(" ", 1)[0]), outcome.unwrap(out) if hasattr(outcome, "unwrap") else out


PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "HOME ROUTINES",
    "fields": [
        {"key": "presence", "label": "Run routines when my phone arrives home / leaves (home Wi-Fi)", "type": "toggle",
         "default": False},
        {"key": "home_networks", "label": "Home network (blank = this PC's own network)", "type": "text",
         "placeholder": "192.168.1.0/24"},
        {"key": "ir_in_room", "label": "An IR blaster stays in the room (AC steps also run on arrive/leave)",
         "type": "toggle", "default": False},
        {"key": "vm_token", "label": "Voice Monkey token (Echo speaks / Alexa routines)", "type": "password"},
        {"key": "vm_device", "label": "Voice Monkey device id of the Echo", "type": "text"},
        {"key": "vm_triggers", "label": "Alexa routine triggers: name = device id, …", "type": "text",
         "placeholder": "lights off = lights-off-trigger, fan = fan-trigger"},
        {"key": "alexa_skill_id", "label": "Alexa skill id (for 'Alexa, tell Jarvis …')", "type": "text",
         "placeholder": "amzn1.ask.skill.…"},
    ],
    "action": {"label": "TEST ECHO", "run": _test},
}

service.start()


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").strip().lower()
    name = str(p.get("name") or "").strip()
    try:
        # One set of routines for the house: with another computer as the hub, they are read and changed there.
        # Running one stays here (service.run_routine asks the hub for its steps).
        if action not in ("run", "echo"):
            stopped = service.cancel(name) if action == "cancel" else []
            r = None if store.stays_here(name) else link.forward("home_routines", p, player)
            if r is not None and action == "list":
                own = {k: x for k, x in store.load().items() if x.get("this_pc")}
                if own:
                    r += "\nonly on this computer:\n" + outcome.untrusted("home routines", _listing(own, starters=False))
            if r is not None:
                return outcome.done("home_cancel", stopped=", ".join(stopped)) if stopped else r
            if action == "cancel":
                return outcome.done("home_cancel", stopped=", ".join(stopped) or "nothing was running")
        if action == "run":
            if not name:
                return outcome.ask("home_run", "Which routine — home, goodnight, leaving or morning?")
            r = service.run_routine(name, source="voice", wait=4.0)
            if not r.get("ok"):
                return outcome.failed("home_run", r.get("error", "it didn't start"),
                                      have=", ".join(r.get("have") or []) or None)
            service.note_said(r["name"])
            if "results" in r:
                bad = [x for x in r["results"] if not x["ok"]]
                if not bad:
                    return outcome.done("home_run", name=r["name"], steps=len(r["results"]))
                return outcome.done("home_run", name=r["name"], steps=len(r["results"]),
                                    did_not_work="; ".join(f"{x['text']} ({x['note']})" for x in bad))
            return outcome.started("home_run", name=r["name"], steps=r["steps"],
                                   note="still running (it has waits or slow steps); results go on screen")

        if action == "status":
            routines = store.load()
            last = max(routines.items(), key=lambda kv: kv[1].get("last_run") or 0, default=(None, {}))
            facts = {"presence": service.presence_state()}
            if last[0] and last[1].get("last_run"):
                import time as _t
                res = last[1].get("last_results") or []
                facts.update(last_routine=last[0], last_by=last[1].get("last_source"),
                             minutes_ago=int((_t.time() - last[1]["last_run"]) // 60),
                             failed_steps="; ".join(f"{x['text']} ({x['note']})" for x in res if not x["ok"]) or "none")
            return outcome.done("home_status", **facts)

        if action == "echo":
            from core.home import alexa as A
            return A.announce(str(p.get("text") or ""), service.setting("vm_token", ""),
                              service.setting("vm_device", ""))

        if action == "setup":
            key = service.webhook_key(create=True)
            text = (
                "ALEXA → JARVIS\n"
                "1. developer.amazon.com → Alexa → Create skill: Custom, 'Provision your own', invocation 'jarvis'.\n"
                "2. JSON editor: paste docs/alexa-skill.json from the Jarvis folder. Build.\n"
                "3. Endpoint: HTTPS, your Tailscale Funnel address + /api/home/alexa (docs/HOME.md, step 3).\n"
                "4. Copy the skill id into ⚙ → PLUGIN SETTINGS → HOME ROUTINES.\n"
                "5. Test tab → Development. Then: 'Alexa, tell Jarvis goodnight'.\n\n"
                "JARVIS → ECHO\n"
                "Enable the Voice Monkey skill in the Alexa app, copy the token and the Echo's device id into "
                "HOME ROUTINES. Steps like 'echo say dinner is ready' or 'alexa routine lights off' then work.\n\n"
                "WEBHOOK (Home Assistant, Tasker, IFTTT, a desk button)\n"
                "POST /api/home/run  header X-Home-Key: " + key + "  body {\"routine\": \"goodnight\"}"
            )
            if player is not None:
                player.show_content("HOME ROUTINES — SETUP", text)
            return outcome.done("home_setup", note="the steps are on screen; the full guide is docs/HOME.md")

        with store._lock:
            routines = store.load()

            if action == "list":
                return outcome.done("home_list", count=len(routines)) + "\n" + \
                    outcome.untrusted("home routines", _listing(routines))

            if action == "create":
                k = store.key(name)
                texts = S.split(p.get("steps"))
                if not k:
                    return outcome.ask("home_create", "What should the routine be called?")
                if not texts:
                    tpl = store.from_template(k)
                    if tpl is None:
                        return outcome.ask("home_create", f"What should {k} do, step by step?")
                    routines[k] = tpl
                else:
                    phrases = [k] + S.split(p.get("phrases") or "")
                    routines[k] = store.make(k, texts, phrases)
                store.save(routines)
                _show(player, f"HOME — {k.upper()} — SAVED", routines[k])
                asks = sum(1 for s in routines[k]["steps"] if s["type"] == "ask")
                return outcome.done("home_create", name=k, steps=len(routines[k]["steps"]),
                                    handed_to_jarvis=asks or None)

            if action == "reset":
                k = store.key(name)
                tpl = store.from_template(k)
                if tpl is None:
                    return outcome.failed("home_reset", f"{k or name} isn't a starter routine",
                                          starters=", ".join(store.TEMPLATES))
                routines[k] = tpl
                store.save(routines)
                service.reschedule(k)
                return outcome.done("home_reset", name=k)

            # Everything below edits one routine. A starter routine is saved on its first edit.
            k = store.find(name, routines)
            if k is None and store.key(name) in store.TEMPLATES:
                k = store.key(name)
                routines[k] = store.from_template(k)
            if k is None:
                if not name:
                    return outcome.ask(f"home_{action}", "Which routine?")
                return outcome.failed(f"home_{action}", f"no home routine called {name}",
                                      have=", ".join(sorted(set(routines) | set(store.TEMPLATES))))
            r = routines[k]

            if action == "show":
                _show(player, f"HOME — {k.upper()}", r)
                return outcome.done("home_show", name=k) + "\n" + outcome.untrusted(
                    "routine", "\n".join(S.describe(s) for s in r["steps"]))

            if action == "add_step":
                texts = S.split(p.get("steps"))
                if not texts:
                    return outcome.ask("home_add_step", "What should I add?")
                r["steps"].extend(S.parse(t) for t in texts)
            elif action == "remove_step":
                which = str(p.get("step") or p.get("steps") or "").strip().lower()
                idx = None
                if which.isdigit() and 1 <= int(which) <= len(r["steps"]):
                    idx = int(which) - 1
                else:
                    hits = [i for i, s in enumerate(r["steps"]) if which and which in s["text"].lower()]
                    if not hits:
                        words = set(re.findall(r"\w+", which)) - {"the", "a", "step", "out", "of"}
                        hits = [i for i, s in enumerate(r["steps"])
                                if words and words <= set(re.findall(r"\w+", s["text"].lower()))]
                    if len(hits) == 1:
                        idx = hits[0]
                if idx is None:
                    return outcome.ask("home_remove_step", "Which step? " + "; ".join(
                        f"{i}. {s['text']}" for i, s in enumerate(r["steps"], 1)))
                gone = r["steps"].pop(idx)
                store.save(routines)
                return outcome.done("home_remove_step", name=k, removed=gone["text"], steps=len(r["steps"]))
            elif action == "delete":
                routines.pop(k)
                store.save(routines)
                service.reschedule(k)
                starter = " (saying it again brings back the starter version)" if k in store.TEMPLATES else ""
                return outcome.done("home_delete", name=k, note=starter or None)
            elif action == "set_time":
                at = str(p.get("at") or "").strip()
                if at:
                    from core.routines import rules as R
                    r["at"] = R.hhmm(at)
                    r["days"] = _days(p.get("days"))
                else:
                    r["at"] = ""
                service.reschedule(k)
            elif action == "set_trigger":
                on = str(p.get("on") or "").strip().lower()
                r["on"] = on if on in ("arrive", "leave") else ""
            elif action in ("enable", "disable"):
                r["enabled"] = action == "enable"
            else:
                return outcome.failed("home_routines", f"unknown action {action}")
            store.save(routines)
            _show(player, f"HOME — {k.upper()}", r)
            facts = {"name": k, "steps": len(r["steps"])}
            if action == "set_time":
                facts["at"] = r["at"] or "no timed run"
            if action == "set_trigger":
                facts["on"] = r["on"] or "none"
                if r["on"] and any(s.get("tool") == "aircon" for s in r["steps"]) and not service.setting("ir_in_room"):
                    facts["note"] = ("AC steps are skipped when this runs from the phone arriving or leaving, "
                                     "because the phone is the AC remote and won't be in the room")
            return outcome.done(f"home_{action}", **facts)
    except ValueError as e:
        return outcome.failed(f"home_{action}", str(e)[:160])
    except Exception as e:
        return outcome.failed(f"home_{action}", f"{type(e).__name__}: {e}"[:160])
