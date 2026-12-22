"""
plugins/data_lab.py — a quick data analyst for lab and experiment data.

    "Analyse the CSV I just downloaded"
    "Fit voltage against current" / "fit it with an exponential"
    "Plot period squared against length with the error column"
    "Histogram of the reaction times"
    "Is column A correlated with column B?"
    "Compare the control and treatment columns"   (Welch's t-test)

Reads CSV, TSV, whitespace-separated .txt/.dat (comment lines starting with
# or % are skipped) and .xlsx, or a table copied to the clipboard. With no file
named it takes the newest data file in Downloads, Desktop or Documents, and it
remembers the last file, so "now try a quadratic" works without repeating it.

Everything is computed here with numpy (plugins/_numerics.py); the model is
never asked to do arithmetic. Fits report each parameter with its 1-sigma
error, R^2 and, when a y-error column is given, reduced chi^2 and its p-value.
The chart (plugins/_plot.py) appears on the HUD and is saved in
reports/data_lab/, together with the full text report.
"""
from __future__ import annotations

import csv
import datetime as dt
import difflib
import io
import json
import math
import re
import time
from pathlib import Path

import numpy as np

from plugins import _numerics as nx

DATA_EXT = {".csv", ".tsv", ".txt", ".dat", ".xlsx", ".xlsm"}
_BASE = Path(__file__).resolve().parent.parent
OUT_DIR = _BASE / "reports" / "data_lab"
STATE = _BASE / "config" / "data_lab.json"

PLUGIN = {
    "name": "data_lab",
    "description": (
        "Quick data analyst for experiment and lab data in CSV, TSV, TXT/DAT or Excel files, or "
        "a table on the clipboard. Use for: summarising a data file (stats per column, outliers, "
        "strongest correlations), fitting a curve to two columns (linear, quadratic, cubic, "
        "proportional, exponential, power, log, gaussian, sine, or auto) with parameter errors, "
        "R^2 and chi-squared, plotting columns with error bars, histograms, correlation with "
        "p-value, and comparing two columns with a t-test. Shows a chart on the HUD. All numbers "
        "are computed exactly, so ALWAYS use this rather than estimating statistics yourself. "
        "Leave 'file' empty to use the last file used or the newest data file in Downloads. "
        "Not for unit conversions or formulas with units (use physics_calc), and not for "
        "editing spreadsheets."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description":
                       "summary (default) | columns | fit | plot | histogram | correlate | compare"},
            "file": {"type": "STRING", "description":
                     "Path or file name, 'clipboard', or empty for the last/newest data file"},
            "x": {"type": "STRING", "description": "X column (name or number from 1). For compare: first column"},
            "y": {"type": "STRING", "description": "Y column. For compare: second column. For histogram: the column"},
            "yerr": {"type": "STRING", "description": "Optional column of y uncertainties, or a fixed number"},
            "model": {"type": "STRING", "description":
                      "For fit: linear, quadratic, cubic, proportional, exponential, power, log, "
                      "gaussian, sine, or auto (default)"},
            "sheet": {"type": "STRING", "description": "Excel sheet name (default: the first)"},
            "drop_outliers": {"type": "BOOLEAN", "description":
                              "For fit: leave out points far from the first fit (over 4 robust sigma) and fit again"},
        },
        "required": [],
    },
}


# ── Finding and reading the file ──────────────────────────────────────────────

def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _remember(path: str, rows: int = 0) -> None:
    try:
        files = {k: v for k, v in (_state().get("files") or {}).items() if k != path}
        if path != "clipboard":
            files[path] = {"when": time.time(), "rows": rows}
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps({"last": path, "when": time.time(),
                                     "files": dict(list(files.items())[-20:])}), encoding="utf-8")
    except OSError:
        pass


def changed_files(max_mb: float = 20) -> list[str]:
    """One line per file analysed here before that has been written to since. Only those: nothing else on the
    disk is opened without being asked."""
    out = []
    for path, seen in (_state().get("files") or {}).items():
        p = Path(path)
        try:
            st = p.stat()
            if st.st_mtime <= float(seen.get("when") or 0) or st.st_size > max_mb * 1e6:
                continue
            t = load_table(p)
        except Exception as e:
            print(f"[data_lab] {p.name}: {e}")
            continue
        was = int(seen.get("rows") or 0)
        flagged = [t.names[i] for i in t.numeric() if nx.outliers(t.cols[i])]
        out.append(f"{p.name} has changed since you analysed it: {t.n} rows"
                   + (f" ({t.n - was:+d})" if was and t.n != was else "")
                   + (f"; possible outliers in {', '.join(flagged[:3])}" if flagged else ""))
    return out


def _search_dirs() -> list[Path]:
    h = Path.home()
    out = [h / "Downloads", h / "Desktop", h / "Documents"]
    out += [h / "OneDrive" / "Desktop", h / "OneDrive" / "Documents"]
    return [p for p in out if p.is_dir()]


def _newest_data_file() -> Path | None:
    best, best_t = None, 0.0
    for d in _search_dirs():
        try:
            for p in d.iterdir():
                if p.is_file() and p.suffix.lower() in DATA_EXT and not p.name.startswith("~$"):
                    t = p.stat().st_mtime
                    if t > best_t:
                        best, best_t = p, t
        except OSError:
            continue
    return best


def resolve_file(name: str) -> tuple[Path | str | None, str]:
    """(path or 'clipboard' or None, how it was chosen)."""
    name = (name or "").strip().strip('"').strip("'")
    if name.lower() in ("clipboard", "paste", "pasted", "copied"):
        return "clipboard", "the clipboard"
    if not name or name.lower() in ("it", "that", "this", "last", "same", "the file", "the data"):
        last = _state().get("last")
        if last and (last == "clipboard" or Path(last).exists()):
            return (last if last == "clipboard" else Path(last)), "the file from last time"
        p = _newest_data_file()
        return (p, "the newest data file") if p else (None, "")
    p = Path(name).expanduser()
    if p.is_file():
        return p, ""
    for d in _search_dirs():
        for cand in (d / name, *(d / (name + e) for e in DATA_EXT)):
            if cand.is_file():
                return cand, ""
    low = name.lower()
    for d in _search_dirs():
        try:
            hits = sorted((q for q in d.iterdir() if q.is_file() and q.suffix.lower() in DATA_EXT
                           and low in q.name.lower()), key=lambda q: -q.stat().st_mtime)
        except OSError:
            hits = []
        if hits:
            return hits[0], ""
    try:
        from plugins import file_finder
        for r in file_finder.search(name, kind="file", limit=20):
            if Path(r["path"]).suffix.lower() in DATA_EXT and Path(r["path"]).is_file():
                return Path(r["path"]), ""
    except Exception:
        pass
    return None, ""


def _num(cell) -> float:
    if cell is None:
        return math.nan
    if isinstance(cell, (int, float)) and not isinstance(cell, bool):
        return float(cell)
    s = str(cell).strip().replace("−", "-").replace(" ", "")
    if not s or s.lower() in ("na", "nan", "n/a", "null", "none", "-", "--", "?"):
        return math.nan
    s = s.rstrip("%")
    try:
        return float(s)
    except ValueError:
        pass
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", s):
        return float(s.replace(",", ""))
    if re.fullmatch(r"-?\d+,\d+", s):                # 1,5 decimal comma
        return float(s.replace(",", "."))
    return math.nan


def _rows_from_text(text: str) -> list[list[str]]:
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith(("#", "%", "//"))]
    if not lines:
        return []
    sample = "\n".join(lines[:20])
    if "\t" in sample:
        delim = "\t"
    else:
        try:
            delim = csv.Sniffer().sniff(sample, delimiters=",;|").delimiter
        except csv.Error:
            delim = None
    if delim is None:
        return [re.split(r"\s+", ln.strip()) for ln in lines]
    return [r for r in csv.reader(io.StringIO("\n".join(lines)), delimiter=delim)]


def _rows_from_xlsx(path: Path, sheet: str = "") -> list[list]:
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb[sheet] if sheet and sheet in wb.sheetnames else wb.worksheets[0]
        if sheet and sheet not in wb.sheetnames:
            low = {s.lower(): s for s in wb.sheetnames}
            if sheet.lower() in low:
                ws = wb[low[sheet.lower()]]
        return [list(r) for r in ws.iter_rows(values_only=True) if any(c is not None for c in r)]
    finally:
        wb.close()


class Table:
    def __init__(self, names: list[str], cols: list[np.ndarray], source: str):
        self.names, self.cols, self.source = names, cols, source

    @property
    def n(self) -> int:
        return max((c.size for c in self.cols), default=0)

    def numeric(self) -> list[int]:
        """Columns that are mostly numbers (at least 2, and at least half the rows)."""
        return [i for i, c in enumerate(self.cols)
                if np.isfinite(c).sum() >= 2 and np.isfinite(c).sum() >= 0.5 * c.size]

    def find(self, ref: str) -> int | None:
        ref = (ref or "").strip()
        if not ref:
            return None
        if re.fullmatch(r"\d+", ref):
            i = int(ref) - 1
            return i if 0 <= i < len(self.cols) else None
        low = [n.lower() for n in self.names]
        r = ref.lower()
        if r in low:
            return low.index(r)
        def bare(s): return re.sub(r"[\s_\-()\[\]/]+|\(.*?\)|\[.*?\]", "", s.lower())
        bl = [bare(n) for n in self.names]
        if bare(ref) in bl:
            return bl.index(bare(ref))
        for i, n in enumerate(low):
            if r in n or (n and n in r):
                return i
        m = difflib.get_close_matches(r, low, n=1, cutoff=0.6)
        return low.index(m[0]) if m else None


def table_from_rows(rows: list[list], source: str) -> Table:
    rows = [r for r in rows if r and any(str(c).strip() for c in r if c is not None)]
    if not rows:
        raise ValueError("the file has no rows")
    width = max(len(r) for r in rows)
    rows = [list(r) + [None] * (width - len(r)) for r in rows]
    first = rows[0]
    numeric_first = sum(1 for c in first if math.isfinite(_num(c)))
    header = numeric_first < max(1, sum(1 for c in first if c not in (None, ""))) / 2
    if header:
        names = [str(c).strip() if c not in (None, "") else f"col{i + 1}" for i, c in enumerate(first)]
        body = rows[1:]
    else:
        names = [f"col{i + 1}" for i in range(width)]
        body = rows
    seen = {}
    for i, n in enumerate(names):
        if n in seen:
            names[i] = f"{n}_{i + 1}"
        seen[n] = 1
    cols = [np.array([_num(r[i]) for r in body], float) for i in range(width)]
    keep = [i for i in range(width) if names[i] and (np.isfinite(cols[i]).any() or header)]
    return Table([names[i] for i in keep], [cols[i] for i in keep], source)


def load_table(where, sheet: str = "") -> Table:
    if where == "clipboard":
        try:
            import pyperclip
            text = pyperclip.paste() or ""
        except Exception as e:
            raise ValueError(f"I couldn't read the clipboard ({e})")
        return table_from_rows(_rows_from_text(text), "the clipboard")
    p = Path(where)
    if p.suffix.lower() in (".xlsx", ".xlsm"):
        return table_from_rows(_rows_from_xlsx(p, sheet), p.name)
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            if "\x00" not in text:
                break
        except UnicodeDecodeError:
            continue
    return table_from_rows(_rows_from_text(text), p.name)


# ── The analyses ──────────────────────────────────────────────────────────────

def _out(stem: str, kind: str, ext: str) -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", stem)[:40] or "data"
    return OUT_DIR / f"{stamp}-{safe}-{kind}{ext}"


def summary(t: Table) -> tuple[str, str]:
    num = t.numeric()
    lines = [f"{t.source}: {t.n} rows, {len(t.cols)} columns ({len(num)} numeric).", ""]
    lines.append(f"{'column':<18}{'n':>6}{'mean':>12}{'std':>12}{'median':>12}{'min':>12}{'max':>12}")
    flagged = []
    for i in num:
        s = nx.describe(t.cols[i])
        lines.append(f"{t.names[i][:17]:<18}{s['n']:>6}{nx.fmt(s.get('mean')):>12}{nx.fmt(s.get('std')):>12}"
                     f"{nx.fmt(s.get('median')):>12}{nx.fmt(s.get('min')):>12}{nx.fmt(s.get('max')):>12}")
        o = nx.outliers(t.cols[i])
        if o:
            flagged.append(f"{t.names[i]}: possible outliers in data rows {', '.join(str(k + 1) for k in o[:8])}"
                           f"{' …' if len(o) > 8 else ''}")
        if s.get("missing"):
            flagged.append(f"{t.names[i]}: {s['missing']} empty or non-numeric cells")
    pairs = []
    for a in range(len(num)):
        for b in range(a + 1, len(num)):
            r, p, n = nx.correlation(t.cols[num[a]], t.cols[num[b]])
            if math.isfinite(r):
                pairs.append((abs(r), r, p, num[a], num[b]))
    pairs.sort(reverse=True)
    if pairs:
        lines += ["", "Strongest correlations:"]
        for _, r, p, a, b in pairs[:5]:
            lines.append(f"  {t.names[a]} ~ {t.names[b]}: r = {r:+.3f} (p = {p:.2g})")
    if flagged:
        lines += ["", "Check:"] + [f"  {f}" for f in flagged]
    spoken = f"{t.source} has {t.n} rows and {len(num)} numeric columns"
    if pairs:
        _, r, p, a, b = pairs[0]
        spoken += f"; the strongest link is {t.names[a]} with {t.names[b]}, r = {r:+.2f}"
    if any("rows" in f for f in flagged):
        spoken += "; some points look like outliers, listed on screen"
    return "\n".join(lines), spoken + "."


def _yerr(t: Table, ref: str, n: int):
    ref = (ref or "").strip()
    if not ref:
        return None, ""
    v = _num(ref)
    if math.isfinite(v) and not re.fullmatch(r"\d+", ref):
        return np.full(n, abs(v)), f"±{ref}"
    i = t.find(ref)
    if i is None:
        try:
            return np.full(n, abs(float(ref))), f"±{ref}"
        except ValueError:
            return None, ""
    return t.cols[i], t.names[i]


def _pick_xy(t: Table, x: str, y: str) -> tuple[int, int]:
    num = t.numeric()
    xi = t.find(x) if x else None
    yi = t.find(y) if y else None
    if x and xi is None:
        raise ValueError(f"there's no column called '{x}'. Columns: {', '.join(t.names)}")
    if y and yi is None:
        raise ValueError(f"there's no column called '{y}'. Columns: {', '.join(t.names)}")
    rest = [i for i in num if i not in (xi, yi)]
    if xi is None:
        if not rest:
            raise ValueError("I need two numeric columns")
        xi = rest.pop(0)
    if yi is None:
        if not rest:
            raise ValueError("I need two numeric columns")
        yi = rest.pop(0)
    return xi, yi


def _far_points(X, Y, f) -> list[int]:
    """Indices whose residual is over 4 robust sigma (1.4826 * MAD) from the fit."""
    with np.errstate(all="ignore"):
        res = Y - np.asarray(f(X), float)
    ok = np.isfinite(res)
    if ok.sum() < 5:
        return []
    med = np.median(res[ok])
    mad = 1.4826 * np.median(np.abs(res[ok] - med))
    if mad <= 0:
        return []
    return [int(i) for i in np.nonzero(ok & (np.abs(res - med) > 4 * mad))[0]]


def do_fit(t: Table, x: str, y: str, yerr: str, model: str, drop: bool = False) -> tuple[str, str, Path | None]:
    xi, yi = _pick_xy(t, x, y)
    X, Y = t.cols[xi].copy(), t.cols[yi].copy()
    E, ename = _yerr(t, yerr, X.size)
    m = nx.model_name(model)
    if m is None:
        return f"I don't know the model '{model}'.", f"I don't know a '{model}' model. Try linear, exponential, power, gaussian or sine.", None
    r = nx.auto_fit(X, Y, E) if m == "auto" else nx.fit(X, Y, m, E)
    if "error" in r:
        return r["error"], f"I couldn't fit that: {r['error']}.", None
    far = _far_points(X, Y, r["f"])
    dropped = []
    if drop and far:
        dropped = far
        Y[far] = np.nan
        r = nx.fit(X, Y, r["model"], E)
        if "error" in r:
            return r["error"], f"I couldn't fit that: {r['error']}.", None
        far = []
    xn, yn = t.names[xi], t.names[yi]
    lines = [f"{yn} against {xn} — {r['model']} fit ({r['formula']}), {r['n']} points"
             + (f", weighted by {ename}" if E is not None else ""), ""]
    if dropped:
        lines.insert(1, ("Left out data rows " if len(dropped) > 1 else "Left out data row ") + ", ".join(str(i + 1) for i in dropped)
                     + " (over 4 robust sigma from the first fit).")
    if far:
        lines.insert(1, ("Data rows " if len(far) > 1 else "Data row ") + ", ".join(str(i + 1) for i in far[:8])
                     + (" sit" if len(far) > 1 else " sits")
                     + " far from the fit. Ask to fit without outliers to leave them out.")
    pretty = []
    for name, v, e in zip(r["names"], r["params"], r["errors"]):
        lines.append(f"  {name:<6} = {nx.fmt_pm(v, e)}")
        pretty.append(f"{name} = {nx.fmt_pm(v, e)}")
    lines += ["", f"R² = {r['r2']:.5f}   rms residual = {nx.fmt(r['rms'])}"]
    if "red_chi2" in r:
        lines.append(f"χ² = {r['chi2']:.3g} for {r['dof']} dof, reduced χ² = {r['red_chi2']:.3g}, p = {r['p_chi2']:.3g}")
        if r["red_chi2"] > 3:
            lines.append("  Reduced χ² well above 1: the model misses the data or the errors are underestimated.")
        elif r["red_chi2"] < 0.3:
            lines.append("  Reduced χ² well below 1: the errors look overestimated.")
    else:
        lines.append("No y errors given, so parameter errors come from the scatter about the fit.")
    if r["model"] == "sine" and r["params"][1]:
        lines.append(f"Period = {nx.fmt(1 / abs(r['params'][1]))}")
    if r["model"] == "exponential" and r["params"][1]:
        k, ek = r["params"][1], r["errors"][1]
        tau, etau = 1 / abs(k), ek / k ** 2
        lines.append(f"{'Decay' if k < 0 else 'Growth'} time 1/|k| = {nx.fmt_pm(tau, etau)};"
                     f" half-life/doubling = {nx.fmt_pm(tau * math.log(2), etau * math.log(2))}")
    if r["model"] == "gaussian":
        lines.append(f"FWHM = {nx.fmt_pm(2.3548 * r['params'][2], 2.3548 * r['errors'][2])}")
    legend = r["formula"] + "\n" + "\n".join(pretty) + f"\nR² = {r['r2']:.4f}"
    if "red_chi2" in r:
        legend += f"   χ²/dof = {r['red_chi2']:.2f}"
    img = None
    try:
        from plugins import _plot
        img = _plot.scatter(_out(t.source, "fit", ".png"), t.cols[xi], t.cols[yi], yerr=E, fit=r["f"],
                            highlight=dropped or far,
                            title=f"{yn} vs {xn} — {r['model']} fit", xlabel=xn, ylabel=yn, legend=legend)
    except Exception as e:
        lines.append(f"(No chart: {e})")
    spoken = f"{r['model'].capitalize()} fit of {yn} against {xn}: " + "; ".join(pretty) + f"; R squared {r['r2']:.4f}"
    if "red_chi2" in r:
        spoken += f", reduced chi squared {r['red_chi2']:.2f}"
    if far:
        spoken += (f". {len(far)} points look like outliers" if len(far) > 1 else ". One point looks like an outlier")
    if dropped:
        spoken += f", after leaving out {len(dropped)} outlier{'s' if len(dropped) > 1 else ''}"
    return "\n".join(lines), spoken + ".", img


def do_plot(t: Table, x: str, y: str, yerr: str) -> tuple[str, str, Path | None]:
    xi, yi = _pick_xy(t, x, y)
    E, ename = _yerr(t, yerr, t.cols[xi].size)
    from plugins import _plot
    X, Y = t.cols[xi], t.cols[yi]
    ok = np.isfinite(X) & np.isfinite(Y)
    monotone = ok.sum() > 2 and bool(np.all(np.diff(X[ok]) > 0))
    img = _plot.scatter(_out(t.source, "plot", ".png"), X, Y, yerr=E, title=f"{t.names[yi]} vs {t.names[xi]}",
                        xlabel=t.names[xi], ylabel=t.names[yi], line=monotone,
                        highlight=nx.outliers(Y))
    r, p, n = nx.correlation(X, Y)
    text = f"{t.names[yi]} against {t.names[xi]}, {n} points" + (f", error bars from {ename}" if ename else "")
    if math.isfinite(r):
        text += f"\nPearson r = {r:+.4f} (p = {p:.3g})"
    return text, f"Here's {t.names[yi]} against {t.names[xi]}.", img


def do_hist(t: Table, col: str) -> tuple[str, str, Path | None]:
    num = t.numeric()
    i = t.find(col) if col else (num[0] if num else None)
    if i is None:
        raise ValueError(f"there's no column called '{col}'. Columns: {', '.join(t.names)}")
    s = nx.describe(t.cols[i])
    from plugins import _plot
    img = _plot.histogram(_out(t.source, "hist", ".png"), t.cols[i], title=f"{t.names[i]} — {s['n']} values",
                          xlabel=t.names[i])
    text = (f"{t.names[i]}: n = {s['n']}, mean = {nx.fmt_pm(s.get('mean', math.nan), s.get('sem', math.nan))} (± sem),"
            f" std = {nx.fmt(s.get('std'))}, median = {nx.fmt(s.get('median'))},"
            f" IQR {nx.fmt(s.get('q1'))} to {nx.fmt(s.get('q3'))}")
    return text, f"{t.names[i]} averages {nx.fmt(s.get('mean'))} with a spread of {nx.fmt(s.get('std'))}.", img


def do_correlate(t: Table, x: str, y: str) -> tuple[str, str]:
    xi, yi = _pick_xy(t, x, y)
    r, p, n = nx.correlation(t.cols[xi], t.cols[yi])
    if not math.isfinite(r):
        return "Not enough paired numbers.", "There aren't enough paired numbers to correlate."
    strength = ("very strong" if abs(r) > .9 else "strong" if abs(r) > .7 else "moderate" if abs(r) > .4
                else "weak" if abs(r) > .2 else "no real")
    sig = "significant" if p < 0.05 else "not significant"
    text = f"{t.names[xi]} vs {t.names[yi]}: r = {r:+.4f}, r² = {r * r:.4f}, p = {p:.3g}, n = {n}"
    return text, (f"{strength.capitalize()} {'positive' if r > 0 else 'negative'} correlation, r = {r:+.2f}, "
                  f"which is {sig} (p = {p:.2g}, {n} pairs).")


def do_compare(t: Table, a: str, b: str) -> tuple[str, str]:
    ai, bi = _pick_xy(t, a, b)
    w = nx.welch(t.cols[ai], t.cols[bi])
    if "error" in w:
        return w["error"], f"I can't compare those: {w['error']}."
    an, bn = t.names[ai], t.names[bi]
    text = (f"{an}: mean {nx.fmt(w['mean_a'])}   {bn}: mean {nx.fmt(w['mean_b'])}\n"
            f"Difference = {nx.fmt_pm(w['diff'], w['diff_err'])}\n"
            f"Welch t = {w['t']:.3f}, dof = {w['dof']:.1f}, two-sided p = {w['p']:.3g}")
    verdict = "a significant difference" if w["p"] < 0.05 else "no significant difference"
    return text, (f"{an} averages {nx.fmt(w['mean_a'])} and {bn} {nx.fmt(w['mean_b'])}: "
                  f"{verdict}, p = {w['p']:.2g}.")


def analyse(parameters: dict) -> tuple[str, str, Path | None, str]:
    """(report text, spoken line, chart path or None, title). Raises ValueError for user errors."""
    action = (parameters.get("action") or "summary").strip().lower()
    where, how = resolve_file(str(parameters.get("file") or ""))
    if where is None:
        raise ValueError("I couldn't find that data file" if parameters.get("file")
                         else "I didn't find a data file in Downloads, Desktop or Documents. Which file?")
    t = load_table(where, str(parameters.get("sheet") or ""))
    _remember(str(where), t.n)
    if not t.numeric():
        raise ValueError(f"{t.source} has no numeric columns")
    x, y = str(parameters.get("x") or ""), str(parameters.get("y") or "")
    img = None
    if action in ("columns", "cols", "headers"):
        text = f"{t.source}: " + ", ".join(f"{i + 1}. {n}" for i, n in enumerate(t.names))
        spoken = f"{t.source} has columns: " + ", ".join(t.names[:12]) + "."
    elif action.startswith("fit") or action in ("regress", "regression", "model"):
        text, spoken, img = do_fit(t, x, y, str(parameters.get("yerr") or ""), str(parameters.get("model") or "auto"),
                                    bool(parameters.get("drop_outliers")))
    elif action.startswith("plot") or action in ("graph", "chart", "scatter"):
        text, spoken, img = do_plot(t, x, y, str(parameters.get("yerr") or ""))
    elif action.startswith("hist") or action in ("distribution",):
        text, spoken, img = do_hist(t, y or x)
    elif action.startswith("corr"):
        text, spoken = do_correlate(t, x, y)
    elif action in ("compare", "ttest", "t-test", "t_test", "difference"):
        text, spoken = do_compare(t, x, y)
    else:
        text, spoken = summary(t)
    if how == "the newest data file":
        spoken = f"Using {t.source} ({how}). " + spoken
    if img:
        text += f"\n\nChart saved: {img}"
    try:
        rep = _out(t.source, action.split()[0] if action else "summary", ".txt")
        rep.parent.mkdir(parents=True, exist_ok=True)
        rep.write_text(text + "\n", encoding="utf-8")
    except OSError:
        pass
    return text, spoken, img, f"DATA LAB · {t.source}"


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        text, spoken, img, title = analyse(parameters or {})
    except ValueError as e:
        return f"Sir, {e}."
    except FileNotFoundError:
        return "Sir, that file has gone missing."
    except Exception as e:
        return f"Sir, the data lab hit an error: {e}"
    if player is not None:
        try:
            player.show_content(title, text)
            if img and hasattr(player, "show_image"):
                player.show_image(str(img), title)
            player.write_log(f"JARVIS: {spoken}")
        except Exception:
            pass
    return spoken
