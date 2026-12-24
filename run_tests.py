"""
run_tests.py — every automatic check this project has, in one command.

    python run_tests.py            everything (about two minutes)
    python run_tests.py --quick    skip the test suites (compile, imports, tools)
    python run_tests.py wake home  only suites whose name contains one of these
    python run_tests.py --jobs 4   four suites at a time, each in its own copy of the
                                   project (they write to config/ and memory/)

What it checks, in order:

  1. compile   every .py file parses (a typo in one plugin is caught here)
  2. imports   every module in core/ gui/ actions/ dashboard/ memory/ providers/
               plugins/ imports, plus ui.py and main.py. A package that isn't
               installed on THIS machine is reported as a skip, not a failure,
               so a Linux run doesn't fail over a Windows-only package.
  3. tools     every action and plugin loads and validates the way the app loads
               them, no two share a name, and every declaration is one Gemini
               accepts (types, required fields, array items, enums). One bad
               declaration stops the whole conversation from connecting, so this
               is the check that matters most after a batch of new plugins.
  4. keys      no tracked file holds anything shaped like a Google key. The phone
               build refuses to run over one, also a made-up one: write a test
               key in two pieces.
  5. suites    every self-test file (core/_*_tests.py, plugins/_tests_*.py,
               providers/_tests*.py, core/home/_tests.py …), each in its own
               process with a time limit.

Needs no network, no microphone, no API key and no screen: the window toolkit
runs offscreen. Exit code 0 means everything passed. CI runs exactly this
(.github/workflows/python.yml), on Windows and Linux.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACKAGES = ("core", "gui", "actions", "dashboard", "memory", "providers", "plugins")
TOP_MODULES = ("ui", "main", "jarvis_sync", "setup")
SUITE_TIMEOUT = 600
DAYS_TIMEOUT = 1800                          # minutes of real work on a slow Windows machine
ALONE = ("core._wholeday._tests",)          # keeps every core busy by itself, so it runs after the others
_ENV = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1", "JARVIS_NO_LOG_FILE": "1", "JARVIS_TESTING": "1"}

_GREEN, _RED, _YEL, _DIM, _END = ("\033[32m", "\033[31m", "\033[33m", "\033[2m", "\033[0m") \
    if sys.stdout.isatty() else ("",) * 5


def _say(status: str, name: str, detail: str = "") -> None:
    colour = {"PASS": _GREEN, "FAIL": _RED, "SKIP": _YEL}.get(status, "")
    print(f"  {colour}{status:4}{_END}  {name}" + (f"  {_DIM}{detail}{_END}" if detail else ""))


def _python_files():
    skip = {"android", "node_modules", ".git", "venv", ".venv", "env", "build", "dist"}
    for p in ROOT.rglob("*.py"):
        if not any(part in skip or part.startswith(".") for part in p.relative_to(ROOT).parts[:-1]):
            yield p


# ── 1. compile ───────────────────────────────────────────────────────────────

def check_compile() -> list[str]:
    failures = []
    n = 0
    for p in sorted(_python_files()):
        n += 1
        try:
            compile(p.read_bytes(), str(p), "exec")
        except SyntaxError as e:
            rel = p.relative_to(ROOT)
            failures.append(f"{rel}:{e.lineno}: {e.msg}")
            _say("FAIL", str(rel), f"line {e.lineno}: {e.msg}")
    if not failures:
        _say("PASS", f"{n} files compile")
    return failures


# ── 2. imports (in a child process, so a module's side effects stay there) ───

_IMPORT_CHILD = r"""
import importlib, json, sys, traceback, os
sys.path.insert(0, os.getcwd())
first_party = set(sys.argv[2].split(","))
out = {}
for m in sys.argv[1].split(","):
    try:
        importlib.import_module(m)
        out[m] = ["ok", ""]
    except ModuleNotFoundError as e:
        top = (e.name or "").split(".")[0]
        if top and top not in first_party:
            out[m] = ["missing", e.name]
        else:
            out[m] = ["fail", "".join(traceback.format_exception_only(type(e), e)).strip()]
    except (ImportError, OSError) as e:
        # A native library this machine lacks (PortAudio, libEGL): environment, not code.
        msg = str(e)
        if any(k in msg for k in (".so", ".dll", "library", "DLL load failed")):
            out[m] = ["missing", msg[:120]]
        else:
            out[m] = ["fail", "".join(traceback.format_exception_only(type(e), e)).strip()]
    except BaseException as e:
        if type(e).__name__ == "PortAudioError":
            # No sound server on this machine (a CI runner, a headless box).
            out[m] = ["missing", "a sound device (PortAudio: " + str(e)[:60] + ")"]
        else:
            out[m] = ["fail", traceback.format_exc()[-1500:]]
print("@@RESULT@@" + json.dumps(out))
"""


def _module_names() -> list[str]:
    mods = []
    for pkg in PACKAGES:
        for p in sorted((ROOT / pkg).rglob("*.py")):
            rel = p.relative_to(ROOT)
            if "__pycache__" in rel.parts or re.search(r"(^_tests|_tests?$|^_smoke)", p.stem):
                continue
            parts = list(rel.with_suffix("").parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            mods.append(".".join(parts))
    return mods + [m for m in TOP_MODULES if (ROOT / f"{m}.py").exists()]


def check_imports() -> list[str]:
    mods = _module_names()
    first = ",".join(set(PACKAGES) | set(TOP_MODULES) | {"config"})
    try:
        r = subprocess.run([sys.executable, "-c", _IMPORT_CHILD, ",".join(mods), first],
                           cwd=ROOT, env=_ENV, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600)
    except subprocess.TimeoutExpired:
        _say("FAIL", "imports", "timed out after 10 minutes (a module blocks on import)")
        return ["imports: timed out"]
    line = next((l for l in r.stdout.splitlines() if l.startswith("@@RESULT@@")), None)
    if line is None:
        tail = (r.stderr or r.stdout)[-2000:]
        _say("FAIL", "imports", "the import process died:\n" + tail)
        return ["imports: process died"]
    res = json.loads(line[len("@@RESULT@@"):])
    failures, missing = [], {}
    for m, (status, detail) in res.items():
        if status == "fail":
            failures.append(f"import {m}: {detail.splitlines()[-1] if detail else ''}")
            _say("FAIL", f"import {m}", detail)
        elif status == "missing":
            missing.setdefault(detail, []).append(m)
    ok = sum(1 for v in res.values() if v[0] == "ok")
    _say("PASS" if not failures else "FAIL", f"{ok}/{len(res)} modules import")
    for what, ms in sorted(missing.items()):
        _say("SKIP", f"{len(ms)} module(s) need {what} (not installed here)", ", ".join(ms[:6]))
    return failures


# ── 3. tools ─────────────────────────────────────────────────────────────────

_GEMINI_TYPES = {"STRING", "NUMBER", "INTEGER", "BOOLEAN", "ARRAY", "OBJECT"}
_SCHEMA_KEYS = {"type", "description", "properties", "required", "items", "enum", "format",
                "nullable", "minimum", "maximum", "minItems", "maxItems", "minLength",
                "maxLength", "pattern", "default", "title", "example", "anyOf",
                "propertyOrdering", "min_items", "max_items", "property_ordering"}


def schema_problems(schema, where: str) -> list[str]:
    """What Gemini would reject in one parameters schema. [] when it is fine."""
    out = []
    if not isinstance(schema, dict):
        return [f"{where}: schema is {type(schema).__name__}, not a dict"]
    t = schema.get("type")
    if "anyOf" not in schema:
        if not isinstance(t, str) or t.upper() not in _GEMINI_TYPES:
            out.append(f"{where}: type {t!r} is not one of {sorted(_GEMINI_TYPES)}")
            return out
    t = str(t or "").upper()
    for k in schema:
        if k not in _SCHEMA_KEYS:
            out.append(f"{where}: unknown schema key {k!r}")
    if "enum" in schema:
        e = schema["enum"]
        if not isinstance(e, list) or not e or not all(isinstance(x, str) for x in e):
            out.append(f"{where}: enum must be a non-empty list of strings")
        elif t != "STRING":
            out.append(f"{where}: enum on a {t} (Gemini only takes enum on STRING)")
    if t == "OBJECT":
        props = schema.get("properties", {})
        if not isinstance(props, dict):
            out.append(f"{where}: properties must be a dict")
            props = {}
        for name, sub in props.items():
            out += schema_problems(sub, f"{where}.{name}")
        req = schema.get("required", [])
        if not isinstance(req, list):
            out.append(f"{where}: required must be a list")
        else:
            for r in req:
                if r not in props:
                    out.append(f"{where}: required names {r!r}, which is not a property")
    elif "properties" in schema or "required" in schema:
        out.append(f"{where}: properties/required on a {t}")
    if t == "ARRAY":
        if "items" not in schema:
            out.append(f"{where}: ARRAY without items")
        else:
            out += schema_problems(schema["items"], f"{where}[]")
    for sub_i, sub in enumerate(schema.get("anyOf") or []):
        out += schema_problems(sub, f"{where}.anyOf[{sub_i}]")
    return out


_TOOLS_CHILD = r"""
import json, os, sys, traceback
sys.path.insert(0, os.getcwd())
from pathlib import Path
out = {"core": [], "actions": [], "plugins": [], "rejected": [], "error": ""}
try:
    core_decls = []
    try:
        import main
        core_decls = list(main.TOOL_DECLARATIONS)
    except ModuleNotFoundError as e:
        out["error"] = f"main.py not importable here ({e.name} missing); checking actions and plugins only"
    except Exception as e:
        if type(e).__name__ != "PortAudioError":
            raise
        out["error"] = "main.py not importable here (no sound device); checking actions and plugins only"
    from core.action_loader import discover_actions, strip_meta
    from core.plugin_loader import discover_plugins
    core_names = {d["name"] for d in core_decls}
    a = discover_actions(Path("actions"), core_names, logger=lambda m: None)
    p = discover_plugins(Path("plugins"), core_names | set(a.names()), logger=lambda m: None)
    out["core"] = strip_meta(core_decls)
    out["actions"] = strip_meta(a.get_tool_declarations())
    out["plugins"] = strip_meta(p.get_tool_declarations())
    for rec in list(getattr(a, "_all_records", [])) + list(getattr(p, "_all_records", [])):
        if not getattr(rec, "valid", True):
            out["rejected"].append([rec.file, rec.error])
except BaseException:
    out["error"] = "CRASH " + traceback.format_exc()[-2000:]
print("@@RESULT@@" + json.dumps(out, default=str))
"""

# A package missing from THIS machine rejects a tool for a reason that is not
# the code's fault (pywinauto on Linux). The loader words it like this:
_MISSING_RE = re.compile(r"Needs a package that is not installed|DISPLAY|cannot open shared object|DLL load failed")


def check_tools() -> list[str]:
    try:
        r = subprocess.run([sys.executable, "-c", _TOOLS_CHILD], cwd=ROOT, env=_ENV,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600)
    except subprocess.TimeoutExpired:
        _say("FAIL", "tools", "loading the tools timed out")
        return ["tools: timed out"]
    line = next((l for l in r.stdout.splitlines() if l.startswith("@@RESULT@@")), None)
    if line is None:
        _say("FAIL", "tools", "the loader process died:\n" + (r.stderr or r.stdout)[-2000:])
        return ["tools: process died"]
    res = json.loads(line[len("@@RESULT@@"):])
    failures = []
    if res["error"].startswith("CRASH"):
        _say("FAIL", "tools", res["error"])
        return ["tools: loader crashed"]
    if res["error"]:
        _say("SKIP", "core tools", res["error"])
    for file, err in res["rejected"]:
        if _MISSING_RE.search(err or ""):
            _say("SKIP", f"{file} not loaded here", err[:120])
        else:
            failures.append(f"{file}: {err}")
            _say("FAIL", f"{file} rejected", err)
    decls = res["core"] + res["actions"] + res["plugins"]
    seen: dict[str, int] = {}
    for d in decls:
        seen[d.get("name", "?")] = seen.get(d.get("name", "?"), 0) + 1
    for name, n in seen.items():
        if n > 1:
            failures.append(f"tool name {name!r} declared {n} times")
            _say("FAIL", f"tool name {name!r} declared {n} times")
    bad = 0
    for d in decls:
        name = d.get("name", "?")
        probs = []
        if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$", str(name)):
            probs.append(f"{name}: invalid function name")
        if not str(d.get("description", "")).strip():
            probs.append(f"{name}: empty description")
        if "parameters" in d:
            probs += schema_problems(d["parameters"], name)
        for pr in probs:
            failures.append(pr)
            _say("FAIL", pr)
            bad += 1
    size = len(json.dumps(decls))
    _say("PASS" if not bad else "FAIL",
         f"{len(decls)} tool declarations valid ({len(res['core'])} core, "
         f"{len(res['actions'])} actions, {len(res['plugins'])} plugins; {size // 1024} KB)")
    # Pydantic is the same model the app hands to the Live API; if it can't
    # build the tool list, the conversation can't start.
    try:
        from google.genai import types  # type: ignore
        types.Tool(function_declarations=[types.FunctionDeclaration(**d) for d in decls])
        _say("PASS", "google-genai accepts the whole tool list")
    except ImportError:
        _say("SKIP", "google-genai not installed; schema checked by rules only")
    except Exception as e:
        failures.append(f"google-genai rejects the tool list: {e}")
        _say("FAIL", "google-genai rejects the tool list", str(e)[:800])
    return failures


# ── 4. suites ────────────────────────────────────────────────────────────────

def check_keys() -> list[str]:
    try:
        r = subprocess.run(["git", "grep", "-nIlE", r"AIza[0-9A-Za-z_-]{35}|AQ\.[0-9A-Za-z_-]{40,}"],
                           cwd=ROOT, capture_output=True, text=True)
    except OSError:
        r = None
    if r is None or r.returncode > 1:               # 0 found, 1 nothing found, more: not a git checkout
        _say("SKIP", "keys", "no git here")
        return []
    for f in r.stdout.splitlines():
        _say("FAIL", f, "something shaped like a Google key (a made-up one goes in two pieces)")
    if not r.stdout:
        _say("PASS", "no keys in the code")
    return [f"key in {f}" for f in r.stdout.splitlines()]


def suite_modules() -> list[str]:
    found = []
    for p in sorted(_python_files()):
        rel = p.relative_to(ROOT)
        if rel.parts[0] not in PACKAGES:
            continue
        if re.fullmatch(r"_tests(_\w+)?|_\w+_tests", p.stem):
            found.append(".".join(rel.with_suffix("").parts))
    return found


def _counts(text: str) -> str:
    m = re.findall(r"(\d+)\s+(?:tests?\s+)?passed(?:,\s*(\d+)\s+failed)?", text)
    if m:
        passed, failed = m[-1]
        return f"{passed} passed" + (f", {failed} failed" if failed else "")
    return ""


def _run_suite(module: str, where: Path) -> tuple:
    """(exit code or 'timeout', output, seconds)"""
    t0 = time.monotonic()
    try:
        r = subprocess.run([sys.executable, "-m", module], cwd=where, env=_ENV, capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           timeout=DAYS_TIMEOUT if module in ALONE else SUITE_TIMEOUT)
        out, code = (r.stdout or "") + (r.stderr or ""), r.returncode
    except subprocess.TimeoutExpired as e:
        out = e.stdout or b""
        out, code = (out if isinstance(out, str) else out.decode("utf-8", "replace"))[-9000:], "timeout"
    return code, out, time.monotonic() - t0


def _run_in_copy(module: str) -> tuple:
    folder = Path(tempfile.mkdtemp(prefix="jarvis-test-")).resolve()     # not Windows' short RUNNER~1 name
    try:
        shutil.copytree(ROOT, folder / "jarvis", ignore=shutil.ignore_patterns(
            ".git", "android", "__pycache__", "node_modules", ".venv", "venv", "env"))
        return _run_suite(module, folder / "jarvis")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _report(module: str, code, out: str, secs: float) -> list[str]:
    if code == 0:
        _say("PASS", module, f"{_counts(out)} {secs:.0f}s".strip())
        if module in ALONE:
            print("\n".join("        " + l for l in out.splitlines() if l.startswith("PASS")))
        return []
    if module in ALONE:                     # a rare failure there has to be understood from its log
        print("\n".join("        " + l[:400] for l in out.splitlines()
                        if not re.match(r"  File |    |\s*$", l))[-20000:])
        _say("FAIL", module, f"exit {code} after {secs:.0f}s")
        return [f"suite {module} ({code})"]
    fails = [l for l in out.splitlines() if re.search(r"\bFAIL|^PASS  day_|Error|Traceback|assert|^\s*[a-z_]\w*(\.\w+)+: ", l)]
    _say("FAIL", module, f"exit {code} after {secs:.0f}s")
    print("\n".join("        " + l for l in (fails[-25:] or out.splitlines()[-25:])))
    return [f"suite {module} ({code})"]


def run_suites(filters: list[str], jobs: int = 1, days: bool = True) -> list[str]:
    failures = []
    mods = [m for m in suite_modules() if (not filters or any(f in m for f in filters))
            and (days or m not in ALONE)]
    if not mods:
        _say("SKIP", "no suites match " + " ".join(filters))
    if jobs <= 1:
        for m in mods:
            failures += _report(m, *_run_suite(m, ROOT))
        return failures
    with ThreadPoolExecutor(jobs) as pool:
        running = {pool.submit(_run_in_copy, m): m for m in mods if m not in ALONE}
        for done in as_completed(running):
            failures += _report(running[done], *done.result())
    for m in mods:
        if m in ALONE:
            failures += _report(m, *_run_in_copy(m))
    return failures


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run every Jarvis check.")
    ap.add_argument("filters", nargs="*", help="only suites whose module name contains one of these")
    ap.add_argument("--quick", action="store_true", help="skip the test suites")
    ap.add_argument("--suites-only", action="store_true", help="only the test suites")
    ap.add_argument("--jobs", type=int, default=1, metavar="N", help="run N suites at a time, each in its own copy")
    ap.add_argument("--no-days", action="store_true", help="leave out the simulated days (core/_wholeday)")
    a = ap.parse_args(argv)
    t0 = time.monotonic()
    failures: list[str] = []
    steps = []
    if not a.suites_only and not a.filters:
        steps += [("compile", check_compile), ("imports", check_imports), ("tools", check_tools), ("keys", check_keys)]
    if not a.quick:
        steps.append(("suites", lambda: run_suites(a.filters, a.jobs, not a.no_days)))
    for name, fn in steps:
        print(f"\n── {name} " + "─" * (60 - len(name)))
        failures += fn()
    print("\n" + "═" * 64)
    took = f"{time.monotonic() - t0:.0f}s"
    if failures:
        print(f"{_RED}{len(failures)} problem(s){_END} in {took}:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(f"{_GREEN}All checks passed{_END} in {took}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
