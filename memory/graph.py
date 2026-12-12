"""
memory/graph.py — a personal knowledge graph: who and what in your life, and how they connect.

THE PROBLEM
    Memory held facts one at a time: relationships/ayse_relation "older sister",
    projects/thesis "thesis on dark matter halos with Prof Lim". Nothing joined them, so
    "how do I know Wei?", "what's connected to my thesis?" or "who's involved in the
    hackathon?" had no answer unless one fact happened to say it all.

WHAT THIS DOES
    Builds a graph from what Jarvis already knows, every time it is asked (it is small):

      nodes   you; people (relationships/<name>_...); projects; places; anything named in a
              relation the user stated.
      edges   - you --[older sister]--> Ayse          from relationships/<name>_relation
              - Ayse --[works at]--> ASML             relations the user told Jarvis
              - thesis --[mentions]--> Prof Lim       a fact about one node naming another
              - Ayse ~~ Delft (talked about together, 3 days)
                                                      names said together in the same
                                                      episode (memory/episodes.py)

    Relations the user states ("remember that Wei is in my lab group") are stored in
    long-term memory under "relations", so they sync, encrypted, to every computer. Every
    other edge is derived and so needs no syncing.

        neighbors("Ayse")       everything one step from Ayse, strongest first
        path("Wei", "thesis")   the shortest chain between two things
        relate / unrelate       add or remove a stated relation
        hubs()                  the most connected things in your life
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from collections import defaultdict, deque

from memory import memory_manager as mm

CATEGORY = "relations"
YOU = "you"
_SEP = " | "


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_]+", " ", (name or "").strip())).lower()


def _title(name: str) -> str:
    n = _norm(name)
    return n if n == YOU else " ".join(w if w.isupper() else w.capitalize() for w in n.split())


class Graph:
    def __init__(self):
        self.kind: dict[str, str] = {}
        self.label: dict[str, str] = {}
        # adj[a][b] = list of (relation, source, weight, forward); forward means "a <rel> b"
        self.adj: dict[str, dict[str, list[tuple[str, str, float, bool]]]] = defaultdict(lambda: defaultdict(list))

    def node(self, name: str, kind: str = "thing") -> str:
        n = _norm(name)
        if not n:
            return ""
        if n not in self.kind or self.kind[n] == "thing":
            self.kind[n] = kind
        raw = re.sub(r"[_\s]+", " ", name.strip())
        self.label.setdefault(n, YOU if n == YOU else raw if raw != raw.lower() else _title(raw))
        return n

    def edge(self, a: str, b: str, rel: str, source: str, weight: float = 1.0) -> None:
        if not a or not b or a == b:
            return
        self.adj[a][b].append((rel, source, weight, True))
        self.adj[b][a].append((rel, source, weight, False))

    def weight(self, a: str, b: str) -> float:
        return sum(e[2] for e in self.adj.get(a, {}).get(b, []))

    def find(self, name: str) -> str | None:
        """Best node for a spoken name: exact, then first word, then a node containing it."""
        n = _norm(name)
        if not n:
            return None
        if n in ("me", "myself", "i", YOU):
            return YOU
        n = re.sub(r"^(my|the)\s+", "", n)
        if n in self.kind:
            return n
        for k in self.kind:
            if k.split()[0] == n or n.split()[0] == k:
                return k
        cands = [k for k in self.kind if n in k or (len(k) > 3 and k in n)]
        return min(cands, key=len) if cands else None


def relation_key(a: str, rel: str, b: str) -> str:
    return "r_" + hashlib.sha1(f"{_norm(a)}|{_norm(rel)}|{_norm(b)}".encode()).hexdigest()[:12]


def _rel_value(a: str, rel: str, b: str) -> str:
    return f"{a.strip()}{_SEP}{rel.strip()}{_SEP}{b.strip()}"


def parse_relation(value: str) -> tuple[str, str, str] | None:
    parts = [p.strip() for p in (value or "").split(_SEP)]
    return tuple(parts) if len(parts) == 3 and all(parts) else None


def relate(a: str, rel: str, b: str) -> str:
    a, rel, b = a.strip(), (rel or "related to").strip(), b.strip()
    if not a or not b:
        raise ValueError("both ends of the relation are needed")
    key = relation_key(a, rel, b)
    mm.update_memory({CATEGORY: {key: {"value": _rel_value(a, rel, b), "source": "user"}}})
    return key


def unrelate(a: str, b: str, rel: str = "") -> int:
    na, nb, nr = _norm(a), _norm(b), _norm(rel)
    with mm._rmw_lock:
        memory = mm.load_memory()
        rels = memory.get(CATEGORY) or {}
        gone = []
        for k, e in rels.items():
            t = parse_relation(mm._entry_value(e))
            if not t:
                continue
            x, r, y = (_norm(p) for p in t)
            if {x, y} == {na, nb} or (x in (na, nb) and y in (na, nb)):
                if not nr or nr == r:
                    gone.append(k)
        for k in gone:
            del rels[k]
        if gone:
            mm.save_memory(memory)
    return len(gone)


_REL_SUFFIX = re.compile(r"_(relation|relationship|is|who)$")


def build(memory: dict | None = None, with_episodes: bool = True) -> Graph:
    memory = mm.load_memory() if memory is None else memory
    g = Graph()
    g.node(YOU, "you")

    # people, from relationships/<name>_<what>
    people: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for key, e in (memory.get("relationships") or {}).items():
        v = mm._entry_value(e)
        name = re.split(r"__|_", key)[0]
        if name and v:
            people[name].append((key, v))
    for name, rows in people.items():
        p = g.node(name, "person")
        rel = next((v for k, v in rows if _REL_SUFFIX.search(k) or k == name), None)
        g.edge(YOU, p, (rel or "knows")[:60], "memory", 3.0)

    # projects and places
    for key, e in (memory.get("projects") or {}).items():
        if mm._entry_value(e):
            g.edge(YOU, g.node(key, "project"), "are working on", "memory", 2.0)
    city = mm._entry_value((memory.get("identity") or {}).get("city"))
    if city:
        g.edge(YOU, g.node(city, "place"), "live in", "memory", 2.0)

    # stated relations
    for e in (memory.get(CATEGORY) or {}).values():
        t = parse_relation(mm._entry_value(e))
        if t:
            a, r, b = t
            g.edge(g.node(a, g.kind.get(_norm(a), "thing")), g.node(b, g.kind.get(_norm(b), "thing")),
                   r, "stated", 3.0)

    # a fact about one node that names another node
    names = sorted((n for n in g.kind if n != YOU and len(n) > 2), key=len, reverse=True)
    pats = {n: re.compile(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])") for n in names}
    for cat in ("relationships", "projects", "wishes", "notes", "preferences", "identity"):
        for key, e in (memory.get(cat) or {}).items():
            v = mm._entry_value(e).lower()
            if not v:
                continue
            owner = None
            if cat == "relationships":
                owner = _norm(re.split(r"__|_", key)[0])
            elif cat == "projects":
                owner = _norm(key)
            for n, pat in pats.items():
                if n != owner and pat.search(v):
                    if owner:
                        g.edge(owner, n, "mentioned with", "memory", 1.5)
                    else:
                        g.edge(YOU, n, _title(key)[:40].lower(), "memory", 1.0)

    # said together on the same day
    if with_episodes:
        try:
            from memory import episodes
            for ep in episodes.all_episodes():
                low = ep.get("value", "").lower()
                there = [n for n, pat in pats.items() if pat.search(low)]
                for i, a in enumerate(there):
                    for b in there[i + 1:]:
                        g.edge(a, b, "talked about together", "together", 0.5)
        except Exception as ex:
            print(f"[Graph] episodes unavailable: {ex}")
    return g


def _phrase(g: Graph, a: str, b: str, rel: str, source: str, forward: bool) -> str:
    """One edge as words, read from a: 'your older sister', 'Ayse works at ASML'."""
    subj, obj = (a, b) if forward else (b, a)
    if source == "together":
        return "talked about together"
    if subj == YOU and g.kind.get(obj) == "person":
        return f"your {rel}" if obj == b else f"{g.label.get(obj, obj)} is your {rel}"
    if subj == YOU and source == "memory" and rel not in ("are working on", "live in", "knows"):
        return f"your {rel}: {g.label.get(obj, obj)}"
    s = "you" if subj == YOU else g.label.get(subj, subj)
    o = "you" if obj == YOU else g.label.get(obj, obj)
    return f"{s} {rel} {o}"


def _summarise(g: Graph, a: str, b: str) -> tuple[str, float]:
    edges = g.adj[a][b]
    phrases: dict[str, float] = defaultdict(float)
    together = 0
    for rel, src, w, fwd in edges:
        if src == "together":
            together += 1
        else:
            phrases[_phrase(g, a, b, rel, src, fwd)] += w
    named = sorted(phrases, key=lambda p: -phrases[p])
    if len(named) > 1:      # a stated or real relation says more than "mentioned with"
        named = [p for p in named if " mentioned with " not in p] or named
    text = "; ".join(named[:3])
    if together:
        text = (text + "; " if text else "") + f"talked about together on {together} day" + ("s" if together != 1 else "")
    return text, sum(e[2] for e in edges)


def neighbors(name: str, limit: int = 12, g: Graph | None = None) -> dict:
    g = g or build()
    n = g.find(name)
    if not n:
        return {"found": False, "name": name, "links": []}
    links = []
    for other in g.adj.get(n, {}):
        text, w = _summarise(g, n, other)
        links.append({"name": g.label.get(other, other), "kind": g.kind.get(other, "thing"),
                      "how": text, "weight": round(w, 1)})
    links.sort(key=lambda l: -l["weight"])
    return {"found": True, "name": g.label.get(n, n), "kind": g.kind.get(n), "links": links[:limit],
            "total": len(links)}


def path(a: str, b: str, g: Graph | None = None, max_hops: int = 5) -> dict:
    """Shortest chain from a to b, preferring strong links (stated/memory over 'together')."""
    g = g or build()
    na, nb = g.find(a), g.find(b)
    if not na or not nb:
        return {"found": False, "missing": [x for x, n in ((a, na), (b, nb)) if not n]}
    if na == nb:
        return {"found": True, "steps": []}
    # Everything links to "you", so a chain through you is the last resort, and a chain of
    # strong links (stated, from memory) beats one of "talked about together".
    for allow_weak, via_you in ((False, False), (True, False), (False, True), (True, True)):
        prev = {na: None}
        q = deque([(na, 0)])
        while q:
            cur, d = q.popleft()
            if cur == nb or d >= max_hops:
                continue
            for nxt, edges in g.adj.get(cur, {}).items():
                if nxt in prev:
                    continue
                if not allow_weak and all(e[1] == "together" for e in edges):
                    continue
                if nxt == YOU and nb != YOU and not via_you:
                    continue
                prev[nxt] = cur
                q.append((nxt, d + 1))
        if nb in prev:
            chain = [nb]
            while prev[chain[-1]] is not None:
                chain.append(prev[chain[-1]])
            chain.reverse()
            steps = []
            for x, y in zip(chain, chain[1:]):
                text, _w = _summarise(g, x, y)
                steps.append({"from": g.label.get(x, x), "to": g.label.get(y, y), "how": text})
            return {"found": True, "steps": steps}
    return {"found": True, "steps": None}


def hubs(limit: int = 10, g: Graph | None = None) -> list[dict]:
    g = g or build()
    rows = []
    for n, nbrs in g.adj.items():
        if n == YOU:
            continue
        rows.append({"name": g.label.get(n, n), "kind": g.kind.get(n, "thing"), "links": len(nbrs),
                     "weight": round(sum(g.weight(n, m) for m in nbrs), 1)})
    rows.sort(key=lambda r: (-r["links"], -r["weight"]))
    return rows[:limit]


def stats(g: Graph | None = None) -> dict:
    g = g or build()
    kinds: dict[str, int] = defaultdict(int)
    for k in g.kind.values():
        kinds[k] += 1
    edges = sum(len(v) for v in g.adj.values()) // 2
    return {"nodes": len(g.kind), "links": edges, **{f"{k}s": v for k, v in kinds.items() if k != "you"},
            "stated_relations": len((mm.load_memory().get(CATEGORY) or {})),
            "as_of": dt.date.today().isoformat()}


def entities(g: Graph | None = None) -> dict[str, str]:
    """{node: kind} for everything but 'you' (used by memory/mentions.py)."""
    g = g or build(with_episodes=False)
    return {n: k for n, k in g.kind.items() if n != YOU}
