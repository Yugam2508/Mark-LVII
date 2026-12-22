"""
plugins/pc_admin.py — the parts of Windows that live in admin consoles.

    "Is the print spooler running?" / "restart it"        services what=status/start/stop/restart name=
    "What scheduled tasks do I have?" / "disable that"    tasks what=list/run/enable/disable name=
    "Are my drives healthy?"                              disk_health
    "Switch the keyboard to Tamil" / "which layouts?"     keyboard what=list/switch name=
    "Look up example.com" / "flush DNS"                   dns what=lookup/flush/show/set name=

Starting, stopping and DNS changes put a confirmation on the HUD first, and Windows then
asks for administrator rights itself. What happened is read back before it is reported.
Services Windows cannot run without are never stopped.
"""
from __future__ import annotations

import re
import socket
import threading
import time

from core import outcome
from plugins import _winps as ps

PLUGIN = {
    "name": "pc_admin",
    "description": (
        "Windows administration. services: is a background service running, start / stop / restart it (what, name). "
        "tasks: Task Scheduler entries that aren't Microsoft's: list, run, enable, disable. disk_health: SMART "
        "health, wear and temperature of the drives (for space use space_saver). keyboard: list the installed input "
        "languages or switch to one (no name = next). dns: lookup a host name or IP, flush the cache, show the servers, "
        "set them (name = cloudflare, google, quad9 or automatic). Changes to services and DNS wait for the user's "
        "confirmation on screen: never say they are done before that. Programs are system_insight, Wi-Fi is pc_care."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["services", "tasks", "disk_health", "keyboard", "dns"]},
            "what": {"type": "STRING", "enum": ["status", "list", "start", "stop", "restart", "run", "enable",
                                                "disable", "switch", "lookup", "flush", "show", "set"]},
            "name": {"type": "STRING", "description": "Service, task, language, host name or DNS provider"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Windows services, scheduled tasks, drive health, keyboard language, DNS.",
}

# Stopping one of these takes down Windows, its security, or the way back in.
VITAL = {s.lower() for s in (
    "RpcSs RpcEptMapper DcomLaunch LSM SamSs EventLog PlugPlay Power ProfSvc Winmgmt CryptSvc BFE mpssvc WinDefend "
    "SecurityHealthService wscsvc gpsvc Schedule BrokerInfrastructure SystemEventsBroker UserManager CoreMessagingRegistrar "
    "nsi Dhcp Dnscache Audiosrv AudioEndpointBuilder KeyIso VaultSvc StateRepository AppXSvc").split()}
DNS_SETS = {"cloudflare": ["1.1.1.1", "1.0.0.1"], "google": ["8.8.8.8", "8.8.4.4"], "quad9": ["9.9.9.9", "149.112.112.112"]}


def _words(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def pick(rows: list[dict], name: str, keys: tuple[str, ...]) -> tuple[dict | None, list[dict]]:
    """(the one that was meant, or None) and every candidate."""
    want = re.sub(r"\b(?:the|service|task)\b", " ", _words(name))
    want = " ".join(want.split())
    if not want:
        return None, []
    exact = [r for r in rows if any(_words(str(r.get(k) or "")) == want for k in keys)]
    if len(exact) == 1:
        return exact[0], exact
    hits = exact or [r for r in rows if any(want in _words(str(r.get(k) or "")) for k in keys)]
    if not hits:
        parts = want.split()
        hits = [r for r in rows if all(any(p in _words(str(r.get(k) or "")) for k in keys) for p in parts)]
    return (hits[0] if len(hits) == 1 else None), hits


def _missed(action: str, name: str, hits: list[dict], key: str) -> str:
    if not hits:
        return outcome.failed(action, f"nothing here is called '{name}'")
    names = ", ".join(str(h.get(key)) for h in hits[:6])
    return outcome.ask(action, f"Which one: {names}?")


# ── services ──────────────────────────────────────────────────────────────────

def _services() -> list[dict]:
    return ps.query("Get-CimInstance Win32_Service | Select-Object Name,DisplayName,State,StartMode")


def _service_state(name: str) -> str:
    got = ps.query(f"Get-CimInstance Win32_Service | Where-Object Name -eq {ps.quote(name)} | Select-Object State")
    return str(got[0].get("State") or "") if got else ""


def _change_service(what: str, s: dict) -> str:
    q = ps.quote(s["Name"])
    ps.elevated({"start": f"Start-Service -Name {q}", "stop": f"Stop-Service -Name {q} -Force",
                 "restart": f"Restart-Service -Name {q} -Force"}[what])
    want, state = ("Stopped" if what == "stop" else "Running"), ""
    for _ in range(10):
        state = _service_state(s["Name"])
        if state == want:
            return outcome.done(f"service_{what}", service=s["DisplayName"], state=state.lower())
        time.sleep(0.5)
    return outcome.unverified(f"service_{what}", f"its state is still {state.lower() or 'unknown'}",
                              service=s["DisplayName"])


def services(what: str, name: str, player) -> str:
    rows = _services()
    if what in ("", "list") and not name:
        broken = [s for s in rows if s.get("StartMode") == "Auto" and s.get("State") != "Running"]
        _show(player, "SERVICES", "Set to start with Windows but not running\n\n"
              + "\n".join(f"{s['DisplayName']} ({s['Name']})" for s in broken))
        return outcome.done("services", running=sum(s.get("State") == "Running" for s in rows), total=len(rows),
                            automatic_but_stopped=len(broken), note="many automatic services stop when idle, "
                                                                    "so this is not a fault by itself")
    if not name:
        return outcome.ask("services", "Which service?")
    s, hits = pick(rows, name, ("Name", "DisplayName"))
    if s is None:
        return _missed("services", name, hits, "DisplayName")
    if what in ("", "status", "list", "show"):
        return outcome.done("service_status", service=s["DisplayName"], state=str(s["State"]).lower(),
                            starts=str(s["StartMode"]).lower())
    if what not in ("start", "stop", "restart"):
        return outcome.failed("services", f"I can't {what} a service")
    if what != "start" and re.sub(r"_[0-9a-f]+$", "", s["Name"].lower()) in VITAL:
        return outcome.failed(f"service_{what}", f"Windows needs {s['DisplayName']}, so I won't {what} it")
    if what == "start" and s["State"] == "Running":
        return outcome.done("service_start", service=s["DisplayName"], state="running", note="it was already running")
    if what == "stop" and s["State"] == "Stopped":
        return outcome.done("service_stop", service=s["DisplayName"], state="stopped", note="it was already stopped")
    if what in ("start", "restart") and s["StartMode"] == "Disabled":
        return outcome.failed(f"service_{what}", f"{s['DisplayName']} is disabled in Windows")
    from core import confirm
    return confirm.request(f"service:{what}", f"{what.capitalize()} {s['DisplayName']}",
                           f"{what.capitalize()} the Windows service {s['DisplayName']} ({s['Name']}). "
                           "Windows will ask for administrator rights.", lambda: _change_service(what, s))


# ── scheduled tasks ───────────────────────────────────────────────────────────

_TASKS = (r"Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\Microsoft\*' } | ForEach-Object { "
          "$i = $_ | Get-ScheduledTaskInfo -ErrorAction SilentlyContinue; [pscustomobject]@{ Name=$_.TaskName; "
          "Path=$_.TaskPath; State=[string]$_.State; Last=$(if ($i.LastRunTime.Year -gt 2000) "
          "{ $i.LastRunTime.ToString('yyyy-MM-dd HH:mm') }); Next=$(if ($i.NextRunTime) "
          "{ $i.NextRunTime.ToString('yyyy-MM-dd HH:mm') }); Result=$i.LastTaskResult } }")
_FINE = {0, 267009, 267011, 267014}       # success, running now, never run, ended by the user


def _task(t: dict) -> str:
    return f"-TaskName {ps.quote(t['Name'])} -TaskPath {ps.quote(t['Path'])}"


def tasks(what: str, name: str, player) -> str:
    rows = ps.query(_TASKS, 40)
    if what in ("", "list", "show", "status") and not name:
        rows.sort(key=lambda t: t.get("Next") or "9999")
        bad = [t for t in rows if t.get("Result") not in _FINE and t.get("Result") is not None and t.get("Last")]
        _show(player, "SCHEDULED TASKS", "\n".join(
            f"{t['Name']}\n    {t['State'].lower()}, next {t.get('Next') or 'not planned'}, last {t.get('Last') or 'never'}"
            + (f" (error {t['Result']})" if t in bad else "") for t in rows) or "None")
        nxt = next((t for t in rows if t.get("Next") and t["State"] != "Disabled"), None)
        return outcome.done("tasks", count=len(rows), last_run_failed=len(bad),
                            next_up=f"{nxt['Name']} at {nxt['Next']}" if nxt else None,
                            note="the list is on screen; Microsoft's own tasks are left out")
    t, hits = pick(rows, name, ("Name",))
    if t is None:
        return _missed("tasks", name, hits, "Name")
    if what in ("", "status", "list", "show"):
        return outcome.done("task", task=t["Name"], state=t["State"].lower(), last_run=t.get("Last") or "never",
                            next_run=t.get("Next") or "not planned", last_result=t.get("Result"))
    if what not in ("run", "enable", "disable"):
        return outcome.failed("tasks", f"I can't {what} a scheduled task")
    if what == "run" and t["State"] == "Disabled":
        return outcome.failed("task_run", f"{t['Name']} is disabled; enable it first")
    verb = {"run": "Start", "enable": "Enable", "disable": "Disable"}[what]
    try:
        ps.run(f"{verb}-ScheduledTask {_task(t)} | Out-Null")
    except ps.PSError as e:
        if e.denied:
            return outcome.failed(f"task_{what}", f"{t['Name']} can only be changed with administrator rights, "
                                                  "in Task Scheduler")
        raise
    if what == "run":
        return outcome.unverified("task_run", "Windows accepted it; the task reports its own result", task=t["Name"])
    now = ps.run(f"[string](Get-ScheduledTask {_task(t)}).State").strip()
    if (now == "Disabled") != (what == "disable"):
        return outcome.unverified(f"task_{what}", f"its state still reads {now.lower()}", task=t["Name"])
    if t["State"] != now:
        from core import undo
        back = "Enable" if what == "disable" else "Disable"
        undo.push_undo(f"{what}d the task {t['Name']}",
                       lambda: ps.run(f"{back}-ScheduledTask {_task(t)} | Out-Null") or f"{t['Name']} is back as it was.")
    return outcome.done(f"task_{what}", task=t["Name"], state=now.lower())


# ── drives ────────────────────────────────────────────────────────────────────

_DISKS = ("Get-PhysicalDisk | ForEach-Object { $r = $null; try { $r = $_ | Get-StorageReliabilityCounter } catch {}; "
          "[pscustomobject]@{ Name=$_.FriendlyName; Type=[string]$_.MediaType; Health=[string]$_.HealthStatus; "
          "State=[string]$_.OperationalStatus; Size=$_.Size; Temp=$r.Temperature; Wear=$r.Wear; Hours=$r.PowerOnHours; "
          "ReadErrors=$r.ReadErrorsUncorrected; WriteErrors=$r.WriteErrorsUncorrected } }")


def judge(d: dict) -> tuple[str, list[str]]:
    """('ok' | 'watch' | 'failing', why)."""
    why, level = [], "ok"
    health = str(d.get("Health") or "")
    if health not in ("Healthy", "", "Unknown"):
        why.append(f"Windows calls it {health.lower()}")
        level = "failing"
    if "Predictive Failure" in str(d.get("State") or ""):
        why.append("it predicts its own failure")
        level = "failing"
    errors = (d.get("ReadErrors") or 0) + (d.get("WriteErrors") or 0)
    if errors:
        why.append(f"{errors} errors it could not correct")
    if (d.get("Wear") or 0) >= 80:
        why.append(f"{d['Wear']}% of its rated writes used")
    hot = 70 if "SSD" in str(d.get("Type")) else 55
    if (d.get("Temp") or 0) >= hot:
        why.append(f"{d['Temp']} °C is hot")
    return ("watch" if why and level == "ok" else level), why


def disk_health(what: str, name: str, player) -> str:
    rows = ps.query(_DISKS, 40)
    if not rows:
        return outcome.failed("disk_health", "Windows listed no drives")
    lines, worst = [], []
    for d in rows:
        level, why = judge(d)
        facts = [str(d.get("Type") or "").replace("Unspecified", ""), f"{(d.get('Size') or 0) / 1e9:.0f} GB"]
        for key, text in (("Temp", "{} °C"), ("Wear", "{}% worn"), ("Hours", "{} hours on")):
            if d.get(key):
                facts.append(text.format(d[key]))
        lines.append(f"{d['Name']}: {level.upper()}\n    " + ", ".join(f for f in facts if f)
                     + (f"\n    {'; '.join(why)}" if why else ""))
        if level != "ok":
            worst.append(f"{d['Name']}: {'; '.join(why)}")
    _show(player, "DRIVE HEALTH", "\n".join(lines))
    no_details = not any(d.get("Hours") or d.get("Temp") for d in rows)
    return outcome.done("disk_health", drives=len(rows), all_healthy=not worst, problems=" | ".join(worst) or "none",
                        advice="back up that drive now" if any("FAILING" in l for l in lines) else None,
                        note="wear and temperature need Jarvis to run as administrator, so only Windows' own "
                             "verdict was checked" if no_details else None)


# ── keyboard language ─────────────────────────────────────────────────────────

def _layouts() -> list[tuple[int, str]]:
    """[(handle, 'English (Singapore)')] for the installed input languages."""
    import ctypes
    user32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.GetKeyboardLayoutList.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    n = user32.GetKeyboardLayoutList(0, None)
    arr = (ctypes.c_void_p * n)()
    user32.GetKeyboardLayoutList(n, arr)
    out = []
    for h in arr:
        h = h or 0
        locale, text = ctypes.create_unicode_buffer(85), ctypes.create_unicode_buffer(128)
        k32.LCIDToLocaleName(h & 0xFFFF, locale, 85, 0)
        k32.GetLocaleInfoEx(locale.value, 0x72, text, 128)          # LOCALE_SENGLISHDISPLAYNAME
        out.append((h, text.value or f"language {h & 0xFFFF:04x}"))
    return out


def _active_layout() -> tuple[int, int]:
    """(window in front, its layout handle)."""
    import ctypes
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.GetKeyboardLayout.restype = ctypes.c_void_p
    hwnd = user32.GetForegroundWindow() or 0
    return hwnd, user32.GetKeyboardLayout(user32.GetWindowThreadProcessId(hwnd, None)) or 0


def choose_layout(layouts: list[tuple[int, str]], now: int, name: str) -> tuple[int, str] | None:
    if name:
        want = _words(name)
        hits = [x for x in layouts if want in _words(x[1])]
        return next((x for x in hits if x[0] != now), hits[0] if hits else None)
    order = [x[0] for x in layouts]
    return layouts[(order.index(now) + 1) % len(layouts)] if now in order else layouts[0]


def keyboard(what: str, name: str, player) -> str:
    if not ps.WINDOWS:
        return outcome.failed("keyboard", "this works on Windows only")
    layouts = _layouts()
    hwnd, now = _active_layout()
    current = next((n for h, n in layouts if h == now), "unknown")
    names = ", ".join(dict.fromkeys(n for _, n in layouts))
    if what not in ("switch", "set", "run") and not name:
        return outcome.done("keyboard", current=current, installed=names)
    pick_ = choose_layout(layouts, now, name)
    if pick_ is None:
        return outcome.failed("keyboard_switch", f"{name} is not installed; add it in Settings, Time & language",
                              installed=names)
    if len(layouts) < 2 or pick_[0] == now:
        return outcome.done("keyboard_switch", current=current, note="that is the one in use already")
    import ctypes
    post = ctypes.windll.user32.PostMessageW
    post.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    post(hwnd, 0x0050, 0, pick_[0])                                 # WM_INPUTLANGCHANGEREQUEST
    for _ in range(10):
        time.sleep(0.1)
        if _active_layout()[1] == pick_[0]:
            return outcome.done("keyboard_switch", current=pick_[1], was=current)
    return outcome.unverified("keyboard_switch", "the window in front did not take the change", asked=pick_[1])


# ── DNS ───────────────────────────────────────────────────────────────────────

def _host(text: str) -> str:
    h = re.sub(r"^[a-z]+://", "", (text or "").strip().lower()).split("/")[0]
    return h if ":" in h and h.count(":") > 1 else h.split(":")[0]


def lookup(name: str) -> str:
    host = _host(name)
    if not re.fullmatch(r"[\w.:-]{1,253}", host):
        return outcome.ask("dns_lookup", "Which host name or address?")
    box: dict = {}

    def work():
        t0 = time.perf_counter()
        try:
            if re.fullmatch(r"[\d.]+|[0-9a-f:]*:[0-9a-f:.]*", host):
                box["name"] = socket.gethostbyaddr(host)[0]
            else:
                box["ips"] = list(dict.fromkeys(a[4][0] for a in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)))
            box["ms"] = round((time.perf_counter() - t0) * 1000)
        except OSError as e:
            box["error"] = str(e)
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(6)
    if "ips" in box:
        return outcome.done("dns_lookup", host=host, addresses=", ".join(box["ips"][:6]), took_ms=box["ms"])
    if "name" in box:
        return outcome.done("dns_lookup", address=host, name=box["name"], took_ms=box["ms"])
    return outcome.failed("dns_lookup", f"no answer for {host}" if "error" in box else "the name server did not answer")


# Not Get-NetIPConfiguration: it fails as a whole when two adapters share an interface number (virtual switches).
_ADAPTERS = ("Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | "
             "Select-Object -ExpandProperty InterfaceIndex -Unique | "
             "ForEach-Object { Get-NetAdapter -InterfaceIndex $_ -ErrorAction SilentlyContinue | "
             "Where-Object Status -eq 'Up' | Select-Object -First 1 } | "
             "ForEach-Object { [pscustomobject]@{ Index=$_.ifIndex; Name=$_.Name; Servers=(@(Get-DnsClient"
             "ServerAddress -InterfaceIndex $_.ifIndex -AddressFamily IPv4).ServerAddresses -join ',') } }")


def _set_dns(provider: str, adapters: list[dict]) -> str:
    want = DNS_SETS.get(provider)
    cmds = [f"Set-DnsClientServerAddress -InterfaceIndex {int(a['Index'])} "
            + (f"-ServerAddresses {','.join(ps.quote(s) for s in want)}" if want else "-ResetServerAddresses")
            for a in adapters]
    ps.elevated("; ".join(cmds + ["Clear-DnsClientCache"]))
    now = ps.query(_ADAPTERS)
    if want and not all(str(a.get("Servers")).split(",") == want for a in now):
        return outcome.unverified("dns_set", "the servers don't read back as asked")
    if lookup("example.com").startswith("status=done"):
        return outcome.done("dns_set", servers=provider, names_resolve=True)
    return outcome.unverified("dns_set", "the servers are set, but names don't resolve now; say 'set DNS to automatic' "
                                         "to go back", servers=provider)


def dns(what: str, name: str, player) -> str:
    if what in ("lookup", "") and name:
        return lookup(name)
    if what == "flush":
        ps.run("Clear-DnsClientCache")
        return outcome.done("dns_flush")
    adapters = ps.query(_ADAPTERS)
    if what != "set":
        return outcome.done("dns_show", servers=" | ".join(f"{a['Name']}: {a['Servers'] or 'none'}" for a in adapters)
                            or "no connection")
    provider = _words(name).replace(" ", "")
    provider = {"auto": "automatic", "default": "automatic", "router": "automatic", "dhcp": "automatic"}.get(provider, provider)
    if provider not in DNS_SETS and provider != "automatic":
        return outcome.ask("dns_set", "Cloudflare, Google, Quad9, or automatic?")
    if not adapters:
        return outcome.failed("dns_set", "there is no active connection to change")
    from core import confirm
    return confirm.request("dns:set", f"Set DNS to {provider}",
                           f"Change the DNS servers of {', '.join(a['Name'] for a in adapters)} from "
                           f"{adapters[0]['Servers'] or 'none'} to {', '.join(DNS_SETS.get(provider, ['the router']))}. "
                           "Windows will ask for administrator rights.", lambda: _set_dns(provider, adapters))


def _show(player, title: str, text: str) -> None:
    if player is not None:
        try:
            player.show_content(title, text)
        except Exception:
            pass


ACTIONS = {"services": services, "tasks": tasks, "disk_health": disk_health, "keyboard": keyboard, "dns": dns}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "").strip().lower()
    fn = ACTIONS.get(action)
    if fn is None:
        return outcome.failed("pc_admin", f"unknown action {action or '(none)'}")
    try:
        return fn(str(p.get("what") or "").strip().lower(), str(p.get("name") or "").strip(), player)
    except Exception as e:
        return outcome.failed(action, str(e)[:200])
