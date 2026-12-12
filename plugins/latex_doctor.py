"""
plugins/latex_doctor.py — checks, builds and explains LaTeX papers and theses.

    "Check my paper"                       action=check   broken \\ref, missing citations, missing figures,
                                                          duplicate labels, TODOs, doubled words, word count
    "Build my thesis"                      action=build   latexmk (or pdflatex + bibtex/biber) in the background;
                                                          the first errors explained in plain words
    "Turn results.csv into a LaTeX table"  action=table   booktabs table, value and error columns merged as
                                                          1.234 \\pm 0.005, copied to the clipboard

The project is the folder given, a .tex file, or else the most recently edited
.tex file under Documents, Desktop or Downloads; the main file is the one with
\\documentclass, and \\input / \\include / \\subfile are followed.

Building needs a TeX distribution (MiKTeX or TeX Live). Everything else is
plain text processing and works without one.
"""
from __future__ import annotations

import datetime as dt
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

PLUGIN = {
    "name": "latex_doctor",
    "description": (
        "LaTeX helper for papers and theses: 'check' finds undefined references, citations missing "
        "from the .bib, unused bib entries, missing figure files, duplicate labels, TODO notes, "
        "doubled words and gives a word count; 'build' compiles the PDF in the background and "
        "explains the first errors; 'table' turns a CSV/Excel file into a LaTeX booktabs table "
        "(error columns merged as ±) and copies it. 'path' is a .tex file or folder; empty = the "
        "most recently edited .tex file."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["check", "build", "table"]},
            "path": {"type": "STRING", "description": "A .tex file or project folder; for table, the data file"},
            "columns": {"type": "STRING", "description": "For table: columns to include, comma-separated (default all)"},
            "caption": {"type": "STRING", "description": "For table: caption"},
        },
        "required": ["action"],
    },
    "brief": "Check, build and explain LaTeX papers; CSV to LaTeX tables.",
}

_SKIP_DIRS = {"node_modules", ".git", "AppData", "$Recycle.Bin", "site-packages"}


# ── Finding the project ───────────────────────────────────────────────────────

def _roots() -> list[Path]:
    h = Path.home()
    return [p for p in (h / "Documents", h / "Desktop", h / "Downloads", h / "OneDrive" / "Documents",
                        h / "OneDrive" / "Desktop", h / "Dropbox") if p.is_dir()]


def _newest_tex(limit_s: float = 3.0) -> Path | None:
    best, best_t, start = None, 0.0, time.time()
    for root in _roots():
        for p in root.rglob("*.tex"):
            if time.time() - start > limit_s:
                break
            if any(part in _SKIP_DIRS for part in p.parts):
                continue
            try:
                t = p.stat().st_mtime
            except OSError:
                continue
            if t > best_t:
                best, best_t = p, t
    return best


def find_main(path: str) -> Path:
    p = Path(path.strip().strip('"')).expanduser() if path and path.strip() else None
    if p is None:
        p = _newest_tex()
        if p is None:
            raise ValueError("I couldn't find a .tex file in Documents, Desktop or Downloads. Which file?")
    if not p.exists():
        raise ValueError(f"{p} doesn't exist")
    folder = p if p.is_dir() else p.parent
    if p.is_file() and "\\documentclass" in _read(p):
        return p
    cands = [q for q in folder.glob("*.tex") if "\\documentclass" in _read(q)]
    if not cands and p.is_file():
        cands = [q for q in folder.parent.glob("*.tex") if "\\documentclass" in _read(q)]
    if not cands:
        if p.is_file():
            return p
        raise ValueError(f"no .tex file with \\documentclass in {folder}")
    for pref in ("main.tex", "thesis.tex", "paper.tex", "manuscript.tex"):
        for c in cands:
            if c.name.lower() == pref:
                return c
    return max(cands, key=lambda q: q.stat().st_mtime)


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def strip_comments(text: str) -> str:
    return re.sub(r"(?<!\\)%.*", "", text)


def collect(main: Path) -> list[tuple[Path, str]]:
    """The main file and everything it \\input/\\include/\\subfile's, comments removed."""
    out, seen = [], set()

    def walk(p: Path):
        if p in seen or len(seen) > 400:
            return
        seen.add(p)
        text = strip_comments(_read(p))
        out.append((p, text))
        for m in re.finditer(r"\\(?:input|include|subfile|import\{[^}]*\})\{([^}]+)\}", text):
            name = m.group(1).strip()
            q = (main.parent / name)
            if not q.suffix:
                q = q.with_suffix(".tex")
            if q.exists():
                walk(q)
    walk(main)
    return out


# ── Static checks ─────────────────────────────────────────────────────────────

_REF = re.compile(r"\\(?:ref|eqref|pageref|autoref|cref|Cref|vref|nameref|labelcref)\*?\{([^}]+)\}")
_LABEL = re.compile(r"\\label\{([^}]+)\}")
_CITE = re.compile(r"\\(?:[a-zA-Z]*cite[a-zA-Z]*|nocite)\*?(?:\[[^\]]*\]){0,2}\{([^}]+)\}")
_BIB = re.compile(r"\\(?:bibliography|addbibresource)(?:\[[^\]]*\])?\{([^}]+)\}")
_GFX = re.compile(r"\\includegraphics\*?(?:\[[^\]]*\])?\{([^}]+)\}")
_GFXPATH = re.compile(r"\\graphicspath\{((?:\{[^}]*\})+)\}")
GFX_EXT = ("", ".pdf", ".png", ".jpg", ".jpeg", ".eps", ".svg")


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def bib_keys(paths: list[Path]) -> dict[str, Path]:
    keys = {}
    for p in paths:
        for m in re.finditer(r"@\s*(\w+)\s*\{\s*([^,\s]+)\s*,", _read(p)):
            if m.group(1).lower() not in ("string", "comment", "preamble"):
                keys[m.group(2)] = p
    return keys


def word_count(files: list[tuple[Path, str]]) -> int:
    total = 0
    for _, text in files:
        body = text.split("\\begin{document}", 1)[-1]
        body = re.sub(r"\\begin\{(equation|align|gather|multline|eqnarray|figure|table|tikzpicture|lstlisting|verbatim)\*?\}"
                      r".*?\\end\{\1\*?\}", " ", body, flags=re.S)
        body = re.sub(r"\$\$.*?\$\$|\$[^$]*\$|\\\[.*?\\\]|\\\(.*?\\\)", " x ", body, flags=re.S)
        body = re.sub(r"\\(?:label|ref|eqref|cite\w*|includegraphics|bibliography\w*|usepackage|input|include|begin|end)"
                      r"\*?(?:\[[^\]]*\])?\{[^}]*\}", " ", body)
        body = re.sub(r"\\[a-zA-Z]+\*?", " ", body)
        total += len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'’-]*", body))
    return total


def check(main: Path) -> dict:
    files = collect(main)
    labels: dict[str, list[str]] = {}
    refs: dict[str, str] = {}
    cites: dict[str, str] = {}
    bibs: list[Path] = []
    figs_missing, todos, doubled = [], [], []
    gfx_dirs = [main.parent]
    for p, text in files:
        rel = p.name
        for m in _GFXPATH.finditer(text):
            gfx_dirs += [main.parent / d for d in re.findall(r"\{([^}]*)\}", m.group(1))]
    for p, text in files:
        rel = p.name
        for m in _LABEL.finditer(text):
            labels.setdefault(m.group(1).strip(), []).append(f"{rel}:{_line_of(text, m.start())}")
        for m in _REF.finditer(text):
            for k in m.group(1).split(","):
                refs.setdefault(k.strip(), f"{rel}:{_line_of(text, m.start())}")
        for m in _CITE.finditer(text):
            for k in m.group(1).split(","):
                if k.strip():
                    cites.setdefault(k.strip(), f"{rel}:{_line_of(text, m.start())}")
        for m in _BIB.finditer(text):
            for b in m.group(1).split(","):
                q = main.parent / b.strip()
                if not q.suffix:
                    q = q.with_suffix(".bib")
                bibs.append(q)
        for m in _GFX.finditer(text):
            name = m.group(1).strip()
            if not any((d / (name + e)).exists() for d in gfx_dirs for e in GFX_EXT):
                figs_missing.append(f"{name} ({rel}:{_line_of(text, m.start())})")
        for m in re.finditer(r"\\todo(?:\[[^\]]*\])?\{([^}]*)\}|\b(TODO|FIXME|XXX)\b[:\s]*([^\n]{0,60})", text):
            note = (m.group(1) or ((m.group(2) or "") + " " + (m.group(3) or ""))).strip()
            todos.append(f"{rel}:{_line_of(text, m.start())} {note[:70]}")
        for m in re.finditer(r"(?<![\\\w])([A-Za-z]{2,})\s+\1\b", text):
            if m.group(1).lower() not in ("that", "had", "is"):
                doubled.append(f"'{m.group(1)} {m.group(1)}' ({rel}:{_line_of(text, m.start())})")
    if not bibs:
        for b in main.parent.glob("*.bib"):
            bibs.append(b)
    keys = bib_keys([b for b in bibs if b.exists()])
    inline = set()
    for _, text in files:   # \bibitem lists count too
        inline |= {m.group(1) for m in re.finditer(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}", text)}
    known = set(keys) | inline
    return {
        "main": main, "files": len(files), "words": word_count(files),
        "undefined_refs": [f"{k} ({w})" for k, w in refs.items() if k not in labels],
        "duplicate_labels": [f"{k} ({', '.join(v)})" for k, v in labels.items() if len(v) > 1],
        "unused_labels": sorted(k for k in labels if k not in refs and not k.startswith(("sec:", "chap:", "ch:"))),
        "missing_cites": [f"{k} ({w})" for k, w in cites.items() if k != "*" and k not in known] if known or bibs else [],
        "unused_bib": sorted(k for k in keys if k not in cites) if "*" not in cites else [],
        "missing_bib_files": [str(b.name) for b in bibs if not b.exists()],
        "missing_figures": figs_missing, "todos": todos, "doubled": doubled[:20],
    }


def report(r: dict) -> tuple[str, str]:
    lines = [f"{r['main'].name}: {r['files']} file{'s' if r['files'] != 1 else ''}, about {r['words']:,} words", ""]
    problems = 0
    for key, title in (("undefined_refs", "References to labels that don't exist"),
                       ("duplicate_labels", "Labels defined twice"),
                       ("missing_cites", "Citations not in the bibliography"),
                       ("missing_bib_files", "Bibliography files not found"),
                       ("missing_figures", "Figures not found"),
                       ("doubled", "Doubled words")):
        if r[key]:
            problems += len(r[key])
            lines.append(f"{title} ({len(r[key])}):")
            lines += [f"  {x}" for x in r[key][:15]] + (["  …"] if len(r[key]) > 15 else [])
            lines.append("")
    if r["todos"]:
        lines.append(f"TODO notes ({len(r['todos'])}):")
        lines += [f"  {x}" for x in r["todos"][:15]]
        lines.append("")
    if r["unused_bib"]:
        lines.append(f"In the .bib but never cited ({len(r['unused_bib'])}): " + ", ".join(r["unused_bib"][:20]))
    if r["unused_labels"]:
        lines.append(f"Labels never referenced ({len(r['unused_labels'])}): " + ", ".join(r["unused_labels"][:20]))
    if problems == 0:
        lines.insert(2, "No broken references, citations or figures.")
    spoken = f"{r['main'].name} is about {r['words']:,} words. "
    if problems:
        bits = []
        for key, word in (("undefined_refs", "broken reference"), ("missing_cites", "missing citation"),
                          ("missing_figures", "missing figure"), ("duplicate_labels", "duplicate label"),
                          ("doubled", "doubled word")):
            if r[key]:
                n = len(r[key])
                bits.append(f"{n} {word}{'s' if n != 1 else ''}")
        spoken += "I found " + ", ".join(bits) + "; details are on screen."
    else:
        spoken += "No broken references, citations or figures."
    if r["todos"]:
        spoken += f" {len(r['todos'])} TODO note{'s' if len(r['todos']) != 1 else ''} left."
    return "\n".join(lines).rstrip(), spoken


# ── Building ──────────────────────────────────────────────────────────────────

EXPLAIN = [
    (r"Undefined control sequence", "a command LaTeX doesn't know: a typo, or a missing \\usepackage"),
    (r"Missing \$ inserted", "maths outside maths mode: a _ or ^ or symbol needs $...$ around it"),
    (r"File `([^']+)' not found", "a file is missing: {0} (a package to install, or a path to fix)"),
    (r"Missing \} inserted|Extra \}, or forgotten", "unbalanced braces { }"),
    (r"Extra alignment tab", "a table row has more & than the column spec allows"),
    (r"Misplaced alignment tab", "an & outside a table: write \\& for an ampersand"),
    (r"Environment (\w+) undefined", "the {0} environment needs its package loaded"),
    (r"\\begin\{(\w+)\} on input line \d+ ended by \\end\{(\w+)\}", "\\begin{{{0}}} is closed by \\end{{{1}}}"),
    (r"There's no line here to end", "a \\\\ line break where there's no line, e.g. after a blank line"),
    (r"Too many \}'s", "a closing brace with no opening brace"),
    (r"Paragraph ended before", "a command's argument runs into a blank line: a missing }"),
    (r"Illegal unit of measure", "a length without a unit, e.g. width=5 instead of 5cm"),
    (r"Missing number, treated as zero", "a length or number argument is missing or malformed"),
    (r"Emergency stop|Fatal error", "LaTeX stopped early; the error just above it is the real cause"),
    (r"Package inputenc Error|Unicode character", "a character the font can't print; use XeLaTeX/LuaLaTeX or a LaTeX command"),
]


def parse_log(log: str) -> dict:
    errors = []
    lines = log.splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("! "):
            msg = ln[2:].strip()
            where = ""
            for nxt in lines[i + 1:i + 12]:
                m = re.match(r"l\.(\d+)\s?(.*)", nxt)
                if m:
                    where = f"line {m.group(1)}: {m.group(2).strip()[:60]}"
                    break
            hint = ""
            for pat, text in EXPLAIN:
                mm = re.search(pat, msg)
                if mm:
                    hint = text.format(*mm.groups())
                    break
            errors.append({"msg": msg, "where": where, "hint": hint})
    return {"errors": errors,
            "undefined_refs": len(re.findall(r"LaTeX Warning: Reference `", log)),
            "undefined_cites": len(re.findall(r"Warning: Citation [`']", log)),
            "overfull": len(re.findall(r"^Overfull \\hbox", log, re.M)),
            "rerun": "Rerun to get" in log, "pages": (re.findall(r"Output written on .*?\((\d+) pages?", log) or [""])[-1]}


def _engine(main: Path) -> str:
    head = _read(main)[:4000]
    if re.search(r"\\usepackage(\[[^\]]*\])?\{fontspec\}|\\setmainfont", head):
        return "xelatex"
    return "pdflatex"


def build(main: Path, timeout: int = 300) -> tuple[str, str]:
    eng = _engine(main)
    log_out = []

    def call(cmd):
        try:
            r = subprocess.run(cmd, cwd=main.parent, capture_output=True, text=True, timeout=timeout,
                               errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            log_out.append(f"$ {' '.join(cmd)}\n{r.stdout[-4000:]}{r.stderr[-2000:]}")
            return r.returncode
        except subprocess.TimeoutExpired:
            log_out.append(f"$ {' '.join(cmd)}\n(timed out after {timeout} s)")
            return -1

    if shutil.which("latexmk") and shutil.which("perl"):
        flag = {"pdflatex": "-pdf", "xelatex": "-xelatex"}[eng]
        call(["latexmk", flag, "-interaction=nonstopmode", main.name])
    elif shutil.which(eng):
        base = [eng, "-interaction=nonstopmode", main.name]
        call(base)
        aux = _read(main.with_suffix(".aux"))
        if "\\abx@aux" in aux or main.with_suffix(".bcf").exists():
            if shutil.which("biber"):
                call(["biber", main.stem])
        elif "\\bibdata" in aux and shutil.which("bibtex"):
            call(["bibtex", main.stem])
        call(base)
        call(base)
    else:
        raise ValueError("no LaTeX found on this PC. Install MiKTeX (miktex.org) or TeX Live, then ask again")
    log = _read(main.with_suffix(".log"))
    info = parse_log(log)
    pdf = main.with_suffix(".pdf")
    fresh = pdf.exists() and time.time() - pdf.stat().st_mtime < timeout + 60
    lines = [f"{main.name} with {eng}: " + (f"PDF built, {info['pages']} pages" if fresh and not info["errors"]
                                           else "PDF built with errors" if fresh else "no PDF")]
    for e in info["errors"][:5]:
        lines.append(f"✗ {e['msg']}" + (f"  [{e['where']}]" if e["where"] else ""))
        if e["hint"]:
            lines.append(f"    → {e['hint']}")
    if info["undefined_refs"] or info["undefined_cites"]:
        lines.append(f"{info['undefined_refs']} undefined reference warnings, {info['undefined_cites']} undefined citations")
    if info["overfull"]:
        lines.append(f"{info['overfull']} overfull lines (text sticking into the margin)")
    try:
        from memory.memory_manager import get_base_dir
        d = get_base_dir() / "reports" / "latex"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{main.stem}.log").write_text("\n\n".join(log_out), encoding="utf-8")
    except Exception:
        pass
    if info["errors"]:
        e = info["errors"][0]
        spoken = (f"The build has {len(info['errors'])} error{'s' if len(info['errors']) != 1 else ''}. "
                  f"The first, {e['where'] or 'somewhere'}, is {e['hint'] or e['msg']}.")
    elif fresh:
        spoken = f"{main.stem} built: {info['pages']} pages" + (
            f", with {info['undefined_refs'] + info['undefined_cites']} unresolved references" if
            info['undefined_refs'] + info['undefined_cites'] else "") + "."
    else:
        spoken = "The build didn't produce a PDF; the log is on screen."
    return "\n".join(lines), spoken


# ── Tables ────────────────────────────────────────────────────────────────────

_ESC = str.maketrans({"&": r"\&", "%": r"\%", "_": r"\_", "#": r"\#", "$": r"\$", "{": r"\{", "}": r"\}"})


def latex_table(path: str, columns: str = "", caption: str = "") -> tuple[str, str]:
    import numpy as np
    from plugins import data_lab
    from plugins import _numerics as nx
    where, _ = data_lab.resolve_file(path)
    if where is None:
        raise ValueError("I couldn't find that data file")
    t = data_lab.load_table(where)
    idx = list(range(len(t.names)))
    if columns.strip():
        idx = []
        for c in columns.split(","):
            i = t.find(c.strip())
            if i is None:
                raise ValueError(f"there's no column '{c.strip()}'")
            idx.append(i)
    # pair "x" with an error column named dx / x_err / err_x / sigma_x / u(x)
    err_of = {}
    for i in idx:
        n = re.sub(r"\s*\(.*?\)|\s*\[.*?\]", "", t.names[i]).strip().lower()
        for j in range(len(t.names)):
            m = re.sub(r"\s*\(.*?\)|\s*\[.*?\]", "", t.names[j]).strip().lower()
            if j != i and m in (f"d{n}", f"{n}_err", f"{n} err", f"err_{n}", f"sigma_{n}", f"δ{n}",
                                f"u({n})", f"{n}_unc", f"delta {n}", f"Δ{n}"):
                err_of[i] = j
    used_err = set(err_of.values())
    cols = [i for i in idx if i not in used_err]
    rows = []
    for r in range(t.n):
        cells = []
        for i in cols:
            v = t.cols[i][r] if r < t.cols[i].size else float("nan")
            if not np.isfinite(v):
                cells.append("--")
            elif i in err_of and np.isfinite(t.cols[err_of[i]][r]):
                txt = nx.fmt_pm(float(v), float(t.cols[err_of[i]][r]))
                m = re.fullmatch(r"\((.+) ± (.+)\)e(-?\d+)", txt)
                if m:
                    cells.append(f"$({m.group(1)} \\pm {m.group(2)})\\times 10^{{{m.group(3)}}}$")
                else:
                    a, b = txt.split(" ± ")
                    cells.append(f"${a} \\pm {b}$")
            else:
                cells.append(f"${nx.fmt(float(v), 5)}$")
        rows.append(" & ".join(cells) + r" \\")
    head = " & ".join(t.names[i].translate(_ESC) for i in cols) + r" \\"
    body = "\n".join("    " + r for r in rows)
    tex = ("\\begin{table}[htbp]\n  \\centering\n"
           + (f"  \\caption{{{caption.translate(_ESC)}}}\n" if caption else "")
           + f"  \\begin{{tabular}}{{{'c' * len(cols)}}}\n    \\toprule\n    {head}\n    \\midrule\n{body}\n"
           "    \\bottomrule\n  \\end{tabular}\n  \\label{tab:" + re.sub(r"\W+", "-", Path(t.source).stem.lower()) + "}\n"
           "\\end{table}\n% needs \\usepackage{booktabs}")
    copied = False
    try:
        import pyperclip
        pyperclip.copy(tex)
        copied = True
    except Exception:
        pass
    merged = len(err_of)
    spoken = (f"Table of {t.n} rows and {len(cols)} columns" + (f", with {merged} error column{'s' if merged != 1 else ''} merged as plus-minus" if merged else "")
              + (". It's on the clipboard." if copied else ". It's on screen."))
    return tex, spoken


# ── Tool ──────────────────────────────────────────────────────────────────────

def _bg_build(main: Path, player) -> None:
    try:
        text, spoken = build(main)
    except ValueError as e:
        text, spoken = str(e), f"Sir, {e}."
    except Exception as e:
        text, spoken = str(e), f"Sir, the LaTeX build failed: {e}"
    try:
        from core import addons, outcome
        addons.notify(f"LaTeX · {main.name}", text,
                      "[SYSTEM] A LaTeX build the user asked for has finished. In one or two sentences "
                      "tell them the result:\n" + outcome.untrusted("latex", spoken), kind="task")
    except Exception:
        pass
    if player is not None:
        try:
            player.show_content(f"LATEX · {main.name}"[:48], text)
        except Exception:
            pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "check").lower()
    try:
        if action == "table":
            tex, spoken = latex_table(str(p.get("path") or ""), str(p.get("columns") or ""), str(p.get("caption") or ""))
            if player is not None:
                try:
                    player.show_content("LATEX TABLE", tex)
                except Exception:
                    pass
            return spoken
        main = find_main(str(p.get("path") or ""))
        if action == "build":
            threading.Thread(target=_bg_build, args=(main, player), name="latex_build", daemon=True).start()
            return f"Building {main.name} now; I'll tell you when it's done."
        text, spoken = report(check(main))
        if player is not None:
            try:
                player.show_content(f"LATEX · {main.name}"[:48], text)
            except Exception:
                pass
        return spoken
    except ValueError as e:
        return f"Sir, {e}."
    except Exception as e:
        return f"Sir, the LaTeX helper hit an error: {e}"
