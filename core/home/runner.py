"""
core/home/runner.py — carry out a routine's steps, in order, on whatever machine is running Jarvis.

The runner knows nothing about the PC, Qt or the voice session. It talks to a host:

    call_tool(name, args) -> str     run one of Jarvis's tools (core/outcome status line back)
    say(text) -> bool                have Jarvis say something (False: nobody to say it to)
    ask(text) -> bool                hand a step to Jarvis to work out with its tools (False: no session)
    echo(text) -> str                have the Amazon Echo say something (core/home/alexa.py)
    alexa(routine) -> str            fire an Alexa routine (core/home/alexa.py)
    sleep(seconds)                   wait (tests pass a fake)
    log(text)

A failed step never stops the routine: "AC on" failing because the phone is in the other room should not
keep the lights off. Each step's result is kept so the user can ask what happened.

On the Raspberry Pi hub, the same runner gets a host whose call_tool reaches the PC or the phone over the
network instead of importing plugins.
"""
from __future__ import annotations

STATUS_OK = ("done", "unverified", "started")


def _status(text: str) -> str:
    """The core/outcome status of a tool's answer: done / unverified / failed / ask / started / ''."""
    t = str(text or "").strip()
    if t.startswith("status="):
        return t.split(None, 1)[0].split("=", 1)[1]
    low = t.lower()
    if any(w in low for w in ("failed", "not available", "error", "couldn't", "could not", "can't")):
        return "failed"
    return "done" if t else "failed"


def _reason(text: str) -> str:
    t = str(text or "")
    if "reason=" in t:
        r = t.split("reason=", 1)[1]
        if r.startswith('"'):
            return r[1:].split('"', 1)[0]
        return r.split(" ", 1)[0]
    return t.split(" -- ", 1)[0][:140]


def run(steps: list[dict], host, should_stop=lambda: False) -> list[dict]:
    """Run each step; returns [{text, ok, note}] in order."""
    results: list[dict] = []
    asks: list[str] = []
    for step in steps:
        if should_stop():
            results.append({"text": step.get("text", ""), "ok": False, "note": "cancelled"})
            continue
        kind = step.get("type")
        ok, note = True, ""
        try:
            if kind == "tool":
                out = host.call_tool(step["tool"], dict(step.get("args") or {}))
                st = _status(out)
                ok = st in STATUS_OK
                note = "" if st == "done" else (st if ok else _reason(out))
            elif kind == "wait":
                host.sleep(float(step.get("seconds") or 0))
            elif kind == "say":
                ok = bool(host.say(step.get("speech") or step.get("text") or ""))
                note = "" if ok else "Jarvis wasn't connected to speak"
            elif kind == "echo":
                out = host.echo(step.get("speech") or "")
                ok = _status(out) in STATUS_OK
                note = "" if ok else _reason(out)
            elif kind == "alexa":
                out = host.alexa(step.get("routine") or "")
                ok = _status(out) in STATUS_OK
                note = "" if ok else _reason(out)
            else:
                asks.append(step.get("text") or "")
                note = "handed to Jarvis"
        except Exception as e:                      # a host bug must not end the routine
            ok, note = False, f"{type(e).__name__}: {e}"[:160]
        results.append({"text": step.get("text", ""), "ok": ok, "note": note})
        host.log(f"[Home] {'✓' if ok else '✗'} {step.get('text', '')}{(' — ' + note) if note else ''}")

    # Steps Jarvis has to work out go in one instruction at the end, so the model sees them together and
    # the quick steps above are not held up by a model round trip.
    if asks:
        handed = False
        try:
            handed = bool(host.ask("\n".join(f"- {a}" for a in asks)))
        except Exception:
            handed = False
        if not handed:
            for r in results:
                if r["note"] == "handed to Jarvis":
                    r.update(ok=False, note="needs Jarvis's voice session, which wasn't connected")
    return results


def summary(name: str, results: list[dict]) -> str:
    bad = [r for r in results if not r["ok"]]
    if not bad:
        return f"{name}: all {len(results)} steps done."
    return f"{name}: {len(results) - len(bad)} of {len(results)} steps done. Didn't work: " + "; ".join(
        f"{r['text']} ({r['note']})" for r in bad)


class FakeHost:
    """For tests: records what would have happened."""

    def __init__(self, tool_answers: dict | None = None, session: bool = True):
        self.calls: list = []
        self.answers = tool_answers or {}
        self.session = session

    def call_tool(self, name, args):
        self.calls.append(("tool", name, args))
        return self.answers.get(name, "status=done action=" + name)

    def say(self, text):
        self.calls.append(("say", text))
        return self.session

    def ask(self, text):
        self.calls.append(("ask", text))
        return self.session

    def echo(self, text):
        self.calls.append(("echo", text))
        return "status=done action=echo"

    def alexa(self, routine):
        self.calls.append(("alexa", routine))
        return "status=done action=alexa"

    def sleep(self, s):
        self.calls.append(("sleep", s))

    def log(self, text):
        pass
