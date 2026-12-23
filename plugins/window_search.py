"""
plugins/window_search.py — "which window was that in?": search the text of every open window at once.

    "Which window mentions the invoice number?"     query="invoice number"
    "Where did I see 'connection refused'?"         query="connection refused"
    "Find the tab with the flight price and open it"   query="flight" focus=true

Twenty windows open, and the thing you need is in one of them: an error in a
terminal, a figure in a PDF, a name in a chat. This reads each window's text
from the accessibility tree (the same reading as window_reader, nothing
leaves the PC), finds the words, and says which windows have them with the
line around each match. focus=true brings the best match to the front.

A browser only exposes the tab that is showing, so a background tab's page
isn't searched; its title is.
"""
from __future__ import annotations

import re
import sys
import time

from core import outcome

TOTAL_BUDGET_S = 14.0
PER_WINDOW_S = 2.5


def find_hits(query: str, text: str, max_hits: int = 3) -> list[str]:
    """Lines of `text` containing every word of the query (case-insensitive), trimmed around the match."""
    words = [w for w in re.findall(r"\w+", (query or "").lower()) if w]
    if not words:
        return []
    phrase = (query or "").strip().lower()
    out = []
    for line in (text or "").splitlines():
        low = line.lower()
        if phrase in low or all(w in low for w in words):
            i = low.find(phrase) if phrase in low else low.find(words[0])
            start = max(0, i - 60)
            snippet = ("…" if start else "") + line[start:start + 160].strip() + ("…" if len(line) > start + 160 else "")
            out.append(snippet)
            if len(out) >= max_hits:
                break
    return out


def rank(results: list[dict]) -> list[dict]:
    """Title matches first, then by number of matching lines."""
    return sorted(results, key=lambda r: (not r["in_title"], -len(r["hits"])))


PLUGIN = {
    "name": "window_search",
    "description": (
        "Searches the TEXT of every open window on this PC for words ('which window mentions the invoice?', 'where "
        "did I see connection refused?') and says which windows contain them, with the matching line. "
        "focus=true brings the best match to the front."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "query": {"type": "STRING", "description": "The words or phrase to find"},
            "focus": {"type": "BOOLEAN", "description": "Bring the best match to the front"},
        },
        "required": ["query"],
    },
    "behavior": "NON_BLOCKING",
    "tier": "extra",
    "brief": "Find which open window contains some text.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    query = str(parameters.get("query") or "").strip()
    if not query:
        return outcome.ask("window_search", "What should I look for?")
    if not sys.platform.startswith("win"):
        return outcome.failed("window_search", "searching windows is built for Windows")
    try:
        from plugins import window_reader as wr
        from plugins.windows_control import _IGNORE, win
        w = win()
        windows = [(h, t) for h, t in w.list()
                   if t and not _IGNORE.match(t.strip()) and not wr._own_pid(wr._pid_of(h))]
        deadline = time.monotonic() + TOTAL_BUDGET_S
        results, skipped = [], 0
        for h, title in windows:
            in_title = bool(find_hits(query, title, 1))
            hits: list[str] = []
            if time.monotonic() < deadline:
                try:
                    text, _src = wr._read_window(h, min(PER_WINDOW_S, deadline - time.monotonic()))
                    hits = find_hits(query, text)
                except Exception:
                    pass
            else:
                skipped += 1
            if in_title or hits:
                app = re.sub(r"(?i)\.exe$", "", wr._process_name(wr._pid_of(h)))
                results.append({"hwnd": h, "title": title, "app": app, "in_title": in_title, "hits": hits})
        results = rank(results)
        if not results:
            return outcome.done("window_search", query=query, found="no open window", searched=len(windows) - skipped,
                                skipped=skipped or None)
        if parameters.get("focus"):
            try:
                w.focus(results[0]["hwnd"])
            except Exception:
                pass
        lines = [f"{r['app']} — {r['title'][:70]}" + "".join(f"\n    {s}" for s in r["hits"][:2]) for r in results[:6]]
        if player:
            try:
                player.show_content(f"FOUND '{query}'"[:60], "\n".join(lines))
            except Exception:
                pass
        return outcome.done("window_search", query=query, windows=len(results),
                            focused=results[0]["title"][:60] if parameters.get("focus") else None,
                            skipped=skipped or None) + "\n" + outcome.untrusted("window text", "\n".join(lines))
    except Exception as e:
        return outcome.failed("window_search", str(e)[:160])
