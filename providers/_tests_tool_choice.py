"""
Small models: the right tools, repaired calls, and a conversation that fits.
    python -m providers._tests_tool_choice

No network and no model: a scripted one speaks through the real engine.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from providers import schema, tool_choice as tc                         # noqa: E402
from providers.base import FunctionCall                                 # noqa: E402
from providers.engine_pipeline import (PipelineEngine, _lighter, _salvage_calls,    # noqa: E402
                                       _ToolTextFilter)

FAILS: list[str] = []


def check(name: str, cond, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" and not cond else ""))
    if not cond:
        FAILS.append(name)


def tool(name, desc, required=(), **props):
    return {"name": name, "description": desc, "parameters": {
        "type": "OBJECT", "required": list(required),
        "properties": {k: v if isinstance(v, dict) else {"type": v} for k, v in props.items()}}}


SETTINGS = tool("computer_settings", "Volume, brightness and the like.", ["action"],
                action={"type": "STRING", "enum": ["volume_up", "volume_set", "connect", "disconnect", "mute"]},
                value="STRING")
DECLS = [tool("open_app", "Opens an application.", ["app_name"], app_name="STRING"), SETTINGS,
         tool("web_search", "Searches the web.", ["query"], query="STRING"),
         tool("reminder", "Reminders at a time.", ["time"], time="STRING", count="INTEGER", loud="BOOLEAN"),
         tool("shopping_list", "The shopping list: add, tick off, read it.", ["items"], items="STRING"),
         tool("sleep_log", "Hours slept each night and the average.", hours="NUMBER"),
         tool("sky_tonight", "Planets, stars and the moon tonight."),
         tool("grade_tracker", "University grades and GPA.", module="STRING"),
         tool("chess_clock", "A clock for chess games.", minutes="NUMBER")]
BY = {d["name"]: d for d in DECLS}


def picking() -> None:
    p = tc.Picker(DECLS, 5, 12000)
    check("everyday tools are always there", p.base == ["open_app", "computer_settings"], p.base)
    check("a way to ask for more is offered", schema._parts(p.tools()[-1])[0] == tc.MORE)
    p.for_request("add milk to the groceries")
    check("the words choose the tool", "shopping_list" in p.names(), p.names())
    before = json.dumps(p.tools())
    check("a follow-up changes nothing", not p.for_request("yes, do it") and json.dumps(p.tools()) == before)
    p.for_request("how did I sleep"), p.for_request("what's my gpa")
    check("the budget holds", len(p.tools()) <= 5 and "grade_tracker" in p.names(), p.names())
    check("the longest unused goes first", "shopping_list" not in p.names(), p.names())
    few = tc.Picker(DECLS[:3], 14, 12000)
    check("everything that fits is simply offered", few.want(["web_search"]) in (True, False)
          and len(few.names()) == 3 and len(few.tools()) == 3, few.names())


def repairing() -> None:
    def fix(name, args):
        return tc.repair(name, args, BY)
    check("right already", fix("open_app", {"app_name": "Chrome"}) == ("open_app", {"app_name": "Chrome"}, ""))
    check("the tool's name in another spelling", fix("openApp", {"app_name": "x"})[0] == "open_app")
    check("functions.open_app", fix("functions.open_app", {"app_name": "x"})[0] == "open_app")
    check("an option's name", fix("open_app", {"app": "x"})[1] == {"app_name": "x"})
    check("an option's value", fix("computer_settings", {"action": "volumeUp"})[1]["action"] == "volume_up"
          and fix("computer_settings", {"action": "set volume", "value": 30})[1]
          == {"action": "volume_set", "value": "30"})
    check("numbers and yes/no", fix("reminder", {"time": "17:00", "count": "3", "loud": "yes"})[1]
          == {"time": "17:00", "count": 3, "loud": True})
    check("arguments inside arguments", fix("open_app", {"arguments": {"app_name": "x"}})[1] == {"app_name": "x"})
    check("empty options are dropped", fix("reminder", {"time": "9", "count": None})[1] == {"time": "9"}
          and fix("reminder", {"time": "9", "count": ""})[2] == "")
    _, _, wrong = fix("computer_settings", {"action": "disconnected"})
    check("a near miss is never guessed", "must be one of" in wrong and "NOT run" in wrong, wrong)
    check("something missing is named", "missing: app_name" in fix("open_app", {})[2])
    check("a tool that does not exist", "no tool called" in fix("order_pizza", {})[2])
    check("a hint at the right one", "shopping_list" in fix("list_groceries", {})[2], fix("list_groceries", {})[2])


def reading() -> None:
    lj = tc.lenient_json
    check("a trailing comma", lj('{"a": 1,}') == {"a": 1})
    check("python instead of JSON", lj("{'a': True, 'b': None}") == {"a": True, "b": None})
    check("cut off before the end", lj('{"app_name": "Chrome') == {"app_name": "Chrome"})
    check("words around it", lj('Sure: {"a": 1} there') == {"a": 1})
    check("not JSON at all", lj("hello") is None and lj("") is None)
    known = set(BY)
    qwen = "<function=open_app>\n<parameter=app_name>\nChrome\n</parameter>\n</function>"
    got = _salvage_calls(qwen, known)
    check("qwen's own way of writing a call", [(c.name, c.args) for c in got]
          == [("open_app", {"app_name": "Chrome"})], got)
    f = _ToolTextFilter()
    said = f.feed('One moment. {"tool": "open_app", "args": {"app_name": "Chrome"}}') + f.flush()
    check("a call after a sentence is not read aloud", said.strip() == "One moment.", said)
    check("and still runs", [c.name for c in _salvage_calls(f.held, known)] == ["open_app"], f.held)


class Model:
    """Yields what the script says, and keeps what it was sent."""

    def __init__(self, script, **caps):
        self.caps = {"tools": True, "tool_format": "openai", "small": True, "max_tools": 5,
                     "max_tool_chars": 12000, "context": 8192, **caps}
        self.model, self.base, self.script, self.sent = "small", "local", list(script), []

    async def chat(self, messages, tools=None, **_k):
        self.sent.append((json.loads(json.dumps(messages)), [t["function"]["name"] for t in tools or []]))
        yield self.script.pop(0) if self.script else {"text": "Fine."}


def call(name, **args):
    return {"tool_calls": [FunctionCall(id=f"c{id(args)}", name=name, args=args)]}


async def talking() -> None:
    cfg = NS(system_instruction="sys", tools=[{"function_declarations": DECLS}])

    async def turn(eng, text):
        ran, said = [], []
        await eng.send_client_content(turns={"role": "user", "parts": [{"text": text}]})

        async def go():
            async for m in eng.receive():
                if m.tool_call:
                    for c in m.tool_call.function_calls:
                        ran.append((c.name, c.args))
                        await eng.send_tool_response(function_responses=[
                            NS(id=c.id, name=c.name, response={"result": "status=done"})])
                sc = m.server_content
                if sc and sc.output_transcription:
                    said.append(sc.output_transcription.text)
                if sc and sc.turn_complete:
                    return
        await asyncio.wait_for(go(), 5)
        return ran, " ".join(said)

    llm = Model([call("shopping_list", item="milk")])
    eng = PipelineEngine(llm, config=cfg)
    ran, _ = await turn(eng, "add milk to my shopping list")
    check("the tool this request needs was offered", "shopping_list" in llm.sent[0][1], llm.sent[0][1])
    check("a wrongly named option reaches the tool right", ran == [("shopping_list", {"items": "milk"})]
          or "missing" in str(llm.sent[1][0][-1]), ran)
    await eng.close()

    llm = Model([call("computer_settings", action="louder"), call("computer_settings", action="volume_up")])
    eng = PipelineEngine(llm, config=cfg)
    ran, _ = await turn(eng, "make it louder")
    check("a wrong option never runs, and the model may correct it",
          ran == [("computer_settings", {"action": "volume_up"})], ran)
    check("having been told what was wrong", "must be one of" in llm.sent[1][0][-1]["content"])
    await eng.close()

    llm = Model([call("more_tools", need="planets and stars"), call("sky_tonight")])
    eng = PipelineEngine(llm, config=cfg)
    ran, _ = await turn(eng, "look up for me")
    check("more tools on request", "sky_tonight" not in llm.sent[0][1] and "sky_tonight" in llm.sent[1][1]
          and ran == [("sky_tonight", {})], (llm.sent[0][1], llm.sent[1][1], ran))
    await eng.close()

    llm = Model([])
    eng = PipelineEngine(llm, config=cfg)
    for i in range(40):
        await turn(eng, f"{i} " + "a long story " * 60)
    sizes = [len(json.dumps(m)) for m, _t in llm.sent]
    check("a long talk stays inside the window", max(sizes) < 8192 * 3.3, max(sizes))
    same = sum(a[0][1] == b[0][1] for a, b in zip(llm.sent[20:], llm.sent[21:]) if len(a[0]) > 1)
    check("and its start rarely moves, so it is not read again every turn", same >= 14, same)
    await eng.close()

    big = "A" * 300_000
    llm = Model([], vision=True)
    eng = PipelineEngine(llm, config=cfg)
    picture = [{"inline_data": {"mime_type": "image/png", "data": big}}, {"text": "what is this?"}]
    await eng.send_client_content(turns={"role": "user", "parts": picture})
    await asyncio.wait_for(anext(eng.receive()), 5)
    check("a screenshot is not trimmed away for its size", big in json.dumps(llm.sent[0][0][-1]))
    await eng.close()

    host, local = Model([], small=False, max_tools=None, context=None), Model([])
    host.base, host.chat = "hosted", None
    eng = PipelineEngine(host, config=cfg, backup=local, small_config=lambda caps: NS(
        system_instruction="short", tools=[{"function_declarations": DECLS[:4]}]))
    await turn(eng, "hello")
    check("a local backup gets its own short instructions", local.sent[0][0][0]["content"] == "short",
          local.sent and local.sent[0][0][0])
    await eng.close()

    lost = Model([])
    lost.base, lost.chat = 'elsewhere', None        # calling it raises, as a dead server would

    def find():
        return Model([{"text": "Here instead."}])
    eng = PipelineEngine(lost, config=cfg, find_backup=find)
    _, said = await turn(eng, "hello")
    check("a model nobody configured steps in", "Here instead" in said, said)
    await eng.close()


def lighter() -> None:
    img = {"role": "user", "content": [{"type": "text", "text": "first"},
                                       {"type": "image_url", "image_url": {"url": "data:x"}}]}
    out = _lighter([img, {"role": "assistant", "content": "ok"}, img], False)
    check("only the newest picture is sent again", isinstance(out[0]["content"], str) and out[2] is img)
    long = {"role": "tool", "content": "<<<UNTRUSTED source=web>>> " + "word " * 5000 + "<<<END UNTRUSTED>>>"}
    cut = _lighter([long], True)[0]["content"]
    check("a long page is cut, and still marked", len(cut) < 6200 and cut.endswith("<<<END UNTRUSTED>>>"))
    check("none for a small model without eyes", "image_url" not in json.dumps(_lighter([img], True, False)))
    check("a large model gets all of it", _lighter([long], False)[0] is long)


def main() -> int:
    picking()
    repairing()
    reading()
    lighter()
    asyncio.run(talking())
    print(f"\n{'ALL PASSED' if not FAILS else str(len(FAILS)) + ' FAILED: ' + ', '.join(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
