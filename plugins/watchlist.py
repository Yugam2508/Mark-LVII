"""
plugins/watchlist.py — films, series, anime, documentaries and videos to watch,
who recommended them, where they are, how far you got and what you thought.

    "Add Dune to my watchlist, Sam recommended it, it's on Netflix"
        action=add title=Dune kind=film by=Sam where=Netflix
    "Add Frieren, anime, cosy, on Crunchyroll"     action=add title=Frieren kind=anime tags=cosy where=Crunchyroll
    "Save this talk for later: https://youtu.be/…"  action=add title="…" kind=video url=https://youtu.be/…
    "What's on my watchlist?"                       action=list
    "Which anime did Sam recommend?"                action=list kind=anime by=Sam
    "Something light for tonight, I have 50 minutes"  action=pick mood=light minutes=50
    "I'm on S2E5 of Severance"                      action=progress title=Severance position=S2E5
    "Watched another episode of Severance"          action=progress title=Severance
    "Finished Dune, 9 out of 10, stunning sound"    action=watched title=Dune rating=9 thoughts="stunning sound"
    "Watchlist stats" / "who gives the best recommendations?"  action=stats
    "Something like Arrival"                        action=suggest title=Arrival
    "Take Dune off the list"                        action=remove title=Dune

pick is deterministic: the oldest-added unwatched item that fits the kind, the
mood and the time you have (a film ~2 h, a documentary ~1.5 h, an episode
~45 min, an anime episode ~25 min, a video ~20 min). On Fridays and Saturdays
the morning briefing suggests one when 3+ things are waiting.

Books, articles, podcasts and games stay in plugins/reading_list.py; this list
is only for things you watch. Kept in "JARVIS Life/Watchlist.json".
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Watchlist.json"
EMPTY = {"items": []}
KINDS = ("film", "series", "anime", "documentary", "video")
MINUTES = {"film": 120, "documentary": 90, "series": 45, "anime": 25, "video": 20}
_KIND_WORDS = {
    "film": ("film", "movie", "cinema"), "series": ("series", "show", "tv", "season"),
    "anime": ("anime",), "documentary": ("documentary", "doc", "docu"),
    "video": ("video", "youtube", "talk", "clip", "lecture"),
}


def _today() -> dt.date:
    return dt.date.today()


def _norm_kind(text, url: str = "") -> str:
    k = str(text or "").strip().lower()
    for kind, words in _KIND_WORDS.items():
        if k and any(k.startswith(w) for w in words):
            return kind
    if re.search(r"youtube\.com|youtu\.be|vimeo\.com|ted\.com", url or "", re.I):
        return "video"
    return "" if k else "film"


def _tags(text) -> list[str]:
    if isinstance(text, (list, tuple)):
        text = ",".join(str(t) for t in text)
    parts = re.split(r"[,;/]|\band\b", str(text or "").lower())
    out = []
    for t in parts:
        t = re.sub(r"\s+", " ", t).strip(" .#")
        if t and t not in out:
            out.append(t[:30])
    return out[:8]


def _open(items: list[dict]) -> list[dict]:
    return [i for i in items if i.get("status") != "watched"]


def match(name: str, items: list[dict]) -> tuple[dict | None, list[dict]]:
    q = str(name or "").strip().lower()
    if not q:
        return None, []
    exact = [i for i in items if i["title"].lower() == q]
    if exact:
        return exact[0], []
    inside = [i for i in items if q in i["title"].lower() or i["title"].lower() in q]
    if len(inside) == 1:
        return inside[0], []
    if inside:
        return None, inside
    close = difflib.get_close_matches(q, [i["title"].lower() for i in items], n=3, cutoff=0.7)
    c = [i for i in items if i["title"].lower() in close]
    return (c[0], []) if len(c) == 1 else (None, c)


def _fmt(it: dict) -> str:
    bits = [f"{it['title']} ({it['kind']})"]
    if it.get("status") == "watching" and it.get("episode"):
        bits.append(f"on S{it.get('season') or 1}E{it['episode']}")
    if it.get("status") == "watched":
        bits.append(f"watched {it.get('watched_on', '')}" +
                    (f", {it['rating']}/10" if it.get("rating") else ""))
    if it.get("where"):
        bits.append(f"on {it['where']}")
    if it.get("by"):
        bits.append(f"from {it['by']}")
    if it.get("tags"):
        bits.append("#" + " #".join(it["tags"]))
    return " · ".join(bits)


def _filter(items: list[dict], kind: str = "", mood: str = "", by: str = "") -> list[dict]:
    out = items
    if kind:
        out = [i for i in out if i["kind"] == kind]
    if by:
        b = by.lower()
        out = [i for i in out if b in str(i.get("by") or "").lower()]
    if mood:
        want = _tags(mood)
        out = [i for i in out if any(w in t or t in w for w in want for t in i.get("tags", []))]
    return out


def choose(items: list[dict], kind: str = "", mood: str = "", minutes: int = 0) -> tuple[dict | None, str]:
    """Oldest-added unwatched item that fits, and a short reason. Mood is dropped if nothing matches it."""
    pool = sorted(_filter(_open(items), kind), key=lambda i: (i.get("added", ""), i["title"].lower()))
    if minutes:
        pool = [i for i in pool if MINUTES.get(i["kind"], 120) <= minutes]
    if not pool:
        return None, ""
    reasons = []
    moody = _filter(pool, mood=mood) if mood else pool
    if mood and moody:
        reasons.append(f"fits '{mood}'")
    elif mood:
        reasons.append(f"nothing tagged '{mood}', so the oldest that fits")
        moody = pool
    it = moody[0]
    if it.get("status") == "watching":
        reasons.append(f"you're part-way through, next is S{it.get('season') or 1}E{(it.get('episode') or 0) + 1}")
    if minutes:
        reasons.append(f"about {MINUTES.get(it['kind'], 120)} min of your {minutes}")
    if it.get("by"):
        reasons.append(f"{it['by']} recommended it")
    reasons.append(f"waiting since {str(it.get('added', ''))[:10]}")
    return it, "; ".join(reasons)


def _avg(vals: list[float]) -> float:
    return round(sum(vals) / len(vals), 1) if vals else 0.0


def stats(items: list[dict], today: dt.date | None = None) -> dict:
    today = today or _today()
    seen = [i for i in items if i.get("status") == "watched"]
    year = [i for i in seen if str(i.get("watched_on", "")).startswith(str(today.year))]
    rated = [i for i in seen if i.get("rating")]
    tags: dict[str, list[float]] = {}
    people: dict[str, list[float]] = {}
    for i in rated:
        for t in i.get("tags", []):
            tags.setdefault(t, []).append(i["rating"])
        if i.get("by"):
            people.setdefault(i["by"], []).append(i["rating"])
    rank = lambda d: sorted(((k, _avg(v), len(v)) for k, v in d.items()), key=lambda r: (-r[1], -r[2], r[0]))
    return {"watched_this_year": len(year), "watched_total": len(seen),
            "average_rating": _avg([i["rating"] for i in rated]) if rated else None,
            "waiting": len(_open(items)), "tags": rank(tags), "recommenders": rank(people)}


def _fallback_suggest(items: list[dict], kind: str = "") -> tuple[list[dict], list[str]]:
    top = [t for t, a, _ in stats(items)["tags"] if a >= 7][:3]
    pool = _open(items)
    if kind:
        pool = [i for i in pool if i["kind"] == kind]
    hits = [i for i in sorted(pool, key=lambda i: i.get("added", "")) if set(i.get("tags", [])) & set(top)]
    return hits[:3], top


def briefing_lines(today: dt.date | None = None) -> list[str]:
    today = today or _today()
    if today.weekday() not in (4, 5):
        return []
    try:
        items = store.load(FILE, EMPTY)["items"]
        if len(_open(items)) < 3:
            return []
        it, _ = choose(items)
    except Exception:
        return []
    if not it:
        return []
    extra = f", from {it['by']}" if it.get("by") else ""
    where = f" on {it['where']}" if it.get("where") else ""
    return [f"Watchlist: for tonight, maybe {it['title']} ({it['kind']}{where}{extra})."]


PLUGIN = {
    "name": "watchlist",
    "description": (
        "The user's watchlist of films, series, anime, documentaries and YouTube videos/talks: add one (with who "
        "recommended it, where to watch, mood tags, url), list it, pick one for tonight by mood and time "
        "available, track series progress ('I'm on S2E5', 'watched another episode'), mark watched with a 1-10 "
        "rating and thoughts, stats (watched this year, average rating, favourite tags, best recommenders), "
        "suggest something like a title, remove. Books, articles, podcasts and games go to reading_list."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "add | list | pick | progress | watched | stats | suggest | remove"},
            "title": {"type": "STRING", "description": "The film/series/video title"},
            "kind": {"type": "STRING", "description": "film | series | anime | documentary | video"},
            "by": {"type": "STRING", "description": "Who recommended it (add) or filter (list)"},
            "where": {"type": "STRING", "description": "Where to watch: Netflix, cinema, YouTube…"},
            "tags": {"type": "STRING", "description": "Mood/genre tags, comma separated: 'light, sci-fi'"},
            "mood": {"type": "STRING", "description": "pick/list: mood or tag wanted, e.g. 'light'"},
            "minutes": {"type": "INTEGER", "description": "pick: minutes available tonight"},
            "url": {"type": "STRING", "description": "Optional link"},
            "position": {"type": "STRING", "description": "progress: where they are, e.g. 'S2E5'"},
            "season": {"type": "INTEGER", "description": "progress: season number"},
            "episode": {"type": "INTEGER", "description": "progress: episode number (omit to add one)"},
            "rating": {"type": "NUMBER", "description": "watched: rating 1-10"},
            "thoughts": {"type": "STRING", "description": "watched: one line on what they thought"},
            "status": {"type": "STRING", "description": "list: unwatched (default) | watching | watched | all"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Films/series/anime/videos to watch: add, pick, progress, rate, stats.",
}


def _int(v) -> int | None:
    try:
        return int(float(v)) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _suggest(p: dict, items: list[dict], player) -> str:
    like = str(p.get("title") or p.get("mood") or "").strip()
    kind = _norm_kind(p.get("kind")) if p.get("kind") else ""
    liked = [i["title"] for i in sorted(items, key=lambda i: -(i.get("rating") or 0))
             if (i.get("rating") or 0) >= 8][:8]
    data = None
    if like:
        try:
            from core import gemini
            prompt = (
                f"Suggest 3 {kind or 'films or series'} similar to {like!r}. The person rated these highly: "
                f"{', '.join(liked) or 'unknown'}. Skip anything in: "
                f"{', '.join(i['title'] for i in items)[:600] or 'nothing'}. "
                'Reply with JSON only: [{"title": "...", "kind": "film|series|anime|documentary|video", '
                '"why": "one short line"}]')
            data = gemini.as_json(prompt, tier=gemini.FAST, timeout_ms=10_000)
        except Exception:
            data = None
    rows = []
    if isinstance(data, list):
        for d in data[:3]:
            if isinstance(d, dict) and str(d.get("title") or "").strip():
                rows.append(f"{str(d['title']).strip()[:80]} ({str(d.get('kind') or '?')[:12]}) - "
                            f"{str(d.get('why') or '').strip()[:120]}")
    if rows:
        text = "\n".join(rows)
        store.show(player, "LIKE " + like.upper()[:40], text)
        return outcome.done("watch suggestions", like=like, source="model", count=len(rows)) + "\n" + \
            outcome.untrusted("model", text)
    hits, top = _fallback_suggest(items, kind)
    if hits:
        text = "\n".join("• " + _fmt(i) for i in hits)
        store.show(player, "FROM YOUR LIST", text)
        return outcome.done("watch suggestions", like=like or None, source="own list",
                            your_best_tags=", ".join(top), count=len(hits), items=text)
    return outcome.done("watch suggestions", like=like or None, source="none", count=0,
                        your_best_tags=", ".join(top) or None,
                        tip="no model answer and nothing on the list matches your best-rated tags")


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").strip().lower()
    title = re.sub(r"\s+", " ", str(p.get("title") or "").strip())[:120]
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            items = data["items"]
            if not isinstance(items, list):
                items = data["items"] = []

            if action == "add":
                url = str(p.get("url") or "").strip()
                if not title and url:
                    title = url
                if not title:
                    return outcome.ask("watchlist add", "What's it called?")
                kind = _norm_kind(p.get("kind"), url)
                if not kind:
                    return outcome.ask("watchlist add", "Is it a film, series, anime, documentary or video?")
                old = next((i for i in items if i["title"].lower() == title.lower()), None)
                it = old or {"id": uuid.uuid4().hex[:8], "title": title, "status": "unwatched",
                             "added": dt.datetime.now().isoformat(timespec="seconds")}
                it["kind"] = kind if (p.get("kind") or not old) else it.get("kind", kind)
                for key in ("by", "where"):
                    if str(p.get(key) or "").strip():
                        it[key] = str(p[key]).strip()[:60]
                if url:
                    it["url"] = url[:400]
                tags = _tags(p.get("tags") or p.get("mood"))
                if tags:
                    it["tags"] = list(dict.fromkeys(it.get("tags", []) + tags))[:10]
                it.setdefault("tags", [])
                if old is None:
                    items.append(it)
                store.save(FILE, data)
                return outcome.done("watchlist updated" if old else "watchlist added", title=title, kind=kind,
                                    by=it.get("by"), where=it.get("where"),
                                    tags=", ".join(it["tags"]) or None, waiting=len(_open(items)))

            if action == "list":
                status = str(p.get("status") or "unwatched").strip().lower()
                rows = items
                if status == "watched":
                    rows = [i for i in items if i.get("status") == "watched"]
                elif status == "watching":
                    rows = [i for i in items if i.get("status") == "watching"]
                elif status != "all":
                    rows = _open(items)
                kind = _norm_kind(p.get("kind")) if p.get("kind") else ""
                rows = _filter(rows, kind, str(p.get("mood") or p.get("tags") or ""), str(p.get("by") or ""))
                rows = sorted(rows, key=lambda i: i.get("added", ""))
                if not rows:
                    return outcome.done("watchlist listed", count=0, status=status, kind=kind or None,
                                        total=len(items))
                text = "\n".join(f"{n}. {_fmt(i)}" for n, i in enumerate(rows, 1))
                store.show(player, "WATCHLIST", text)
                return outcome.done("watchlist listed", count=len(rows), status=status) + "\n" + \
                    outcome.untrusted("watchlist", text)

            if action == "pick":
                kind = _norm_kind(p.get("kind")) if p.get("kind") else ""
                minutes = max(0, _int(p.get("minutes")) or 0)
                mood = str(p.get("mood") or p.get("tags") or "").strip()
                it, why = choose(items, kind, mood, minutes)
                if not it:
                    shortest = min((MINUTES[i["kind"]] for i in _filter(_open(items), kind)), default=None)
                    return outcome.done("watchlist pick", found=False, waiting=len(_open(items)),
                                        kind=kind or None, minutes=minutes or None,
                                        shortest_minutes=shortest)
                return outcome.done("watchlist pick", found=True, reason=why, url=it.get("url")) + "\n" + \
                    outcome.untrusted("watchlist", _fmt(it))

            if action == "stats":
                s = stats(items)
                fav = ", ".join(f"{t} ({a})" for t, a, _ in s["tags"][:3]) or None
                best = ", ".join(f"{b} ({a} avg, {n})" for b, a, n in s["recommenders"][:3]) or None
                text = (f"Watched this year: {s['watched_this_year']} (all time {s['watched_total']})\n"
                        f"Average rating: {s['average_rating'] or '-'}\nWaiting: {s['waiting']}\n"
                        f"Favourite tags: {fav or '-'}\nBest recommenders: {best or '-'}")
                store.show(player, "WATCHLIST STATS", text)
                return outcome.done("watchlist stats", watched_this_year=s["watched_this_year"],
                                    watched_total=s["watched_total"], average_rating=s["average_rating"],
                                    waiting=s["waiting"], favourite_tags=fav, best_recommenders=best)

            if action == "suggest":
                return _suggest(p, items, player)

            if action not in ("progress", "watched", "remove"):
                return outcome.failed("watchlist", f"unknown action '{action}'",
                                      valid="add, list, pick, progress, watched, stats, suggest, remove")
            if not title:
                pool = [i for i in items if i.get("status") == "watching"] if action == "progress" else []
                if len(pool) == 1:
                    it, many = pool[0], []
                else:
                    return outcome.ask(f"watchlist {action}", "Which title?")
            else:
                it, many = match(title, items)
            if it is None:
                if many:
                    return outcome.ask(f"watchlist {action}", "Which one: " + "; ".join(
                        i["title"] for i in many[:5]) + "?")
                if action == "remove":
                    return outcome.failed("watchlist remove", "it isn't on the watchlist", title=title)
                if action == "progress":
                    return outcome.ask("watchlist progress", f"{title} isn't on the watchlist. Add it as a series?")
                # Watched something never added: record it anyway so stats see it.
                it = {"id": uuid.uuid4().hex[:8], "title": title, "kind": _norm_kind(p.get("kind")) or "film",
                      "status": "unwatched", "tags": _tags(p.get("tags")),
                      "added": dt.datetime.now().isoformat(timespec="seconds")}
                if str(p.get("by") or "").strip():
                    it["by"] = str(p["by"]).strip()[:60]
                items.append(it)

            if action == "remove":
                items.remove(it)
                store.save(FILE, data)
                return outcome.done("watchlist removed", title=it["title"], waiting=len(_open(items)))

            if action == "progress":
                pos = re.search(r"s(?:eason)?\s*(\d+)\s*[,x:]?\s*e(?:p(?:isode)?)?\s*(\d+)",
                                str(p.get("position") or ""), re.I)
                season = _int(pos.group(1)) if pos else _int(p.get("season"))
                episode = _int(pos.group(2)) if pos else _int(p.get("episode"))
                if not pos and episode is None:
                    lone = re.search(r"\d+", str(p.get("position") or ""))
                    episode = int(lone.group(0)) if lone else None
                if season is not None and season < 1 or episode is not None and episode < 0:
                    return outcome.ask("watchlist progress", "Which season and episode, like S2E5?")
                if season is not None and season != it.get("season") and episode is None:
                    episode = 0
                if episode is None:
                    episode = (it.get("episode") or 0) + 1
                it["season"] = season or it.get("season") or 1
                it["episode"] = episode
                if it.get("status") != "watched":
                    it["status"] = "watching"
                it["updated"] = _today().isoformat()
                store.save(FILE, data)
                return outcome.done("watchlist progress", title=it["title"], season=it["season"],
                                    episode=it["episode"], kind=it["kind"])

            # watched
            rating = None
            if p.get("rating") not in (None, ""):
                try:
                    rating = float(p["rating"])
                except (TypeError, ValueError):
                    rating = None
                if rating is None or not 1 <= rating <= 10:
                    return outcome.ask("watchlist watched", "Out of 10, from 1 to 10, how was it?")
                rating = int(rating) if rating == int(rating) else round(rating, 1)
            it["status"] = "watched"
            it["watched_on"] = _today().isoformat()
            if rating is not None:
                it["rating"] = rating
            if str(p.get("thoughts") or "").strip():
                it["thoughts"] = str(p["thoughts"]).strip()[:200]
            store.save(FILE, data)
            return outcome.done("watchlist watched", title=it["title"], rating=it.get("rating"),
                                recommended_by=it.get("by"), waiting=len(_open(items)),
                                ask_rating=True if rating is None else None)
    except Exception as e:
        return outcome.failed(f"watchlist {action}", str(e)[:160])
