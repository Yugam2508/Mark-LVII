"""
memory/semantic.py — find a memory by what it MEANS, not only by the words in it.

THE PROBLEM
    recall_memory matched words. "What's my sister into?" found nothing when the store said
    relationships/ayse: "older sister, loves pottery", because neither "into" nor "sister's
    hobbies" is in it. Same for the conversation log: "what did I say about money?" missed
    the day you talked about "saving for a GPU".

WHAT THIS DOES
    Turns each memory (and each line of the conversation log) into a vector, once, keeps the
    vectors in memory/embeddings/ on THIS computer, and ranks by cosine similarity to the
    question. Everything runs locally. Nothing is sent anywhere.

    Three engines, the best one available is used (setting: LONG-TERM MEMORY -> engine):

      fastembed  real semantic search on the CPU, ~70 MB model fetched once.
                 Optional:  pip install fastembed
      ollama     if Ollama is running with an embedding model: EmbeddingGemma, which "get ready
                 to work offline" downloads, or nomic-embed-text. Uses httpx, already installed.
      builtin    no download, no package: hashed words, word pairs and letter-trigrams.
                 Not true meaning, but it forgives plurals, typos and word order, and it
                 is what runs until one of the others is ready.

    The model load is slow the first time (seconds), so it happens on a background thread;
    until it is done, searches use builtin. A search never waits for a download.

    The cache is per engine and per computer, is git-ignored (memory/ is), and is never
    synced: each PC rebuilds its own from the (synced) memory.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from functools import lru_cache
from pathlib import Path

import numpy as np

from memory.memory_manager import BASE_DIR

CACHE_DIR = BASE_DIR / "memory" / "embeddings"
NAMESPACE = "long_term_memory"
BUILTIN_DIM = 2048
OLLAMA_URL = "http://127.0.0.1:11434"
# Best first. Measured Dec 2026 on 24 passages asked for in other words: EmbeddingGemma put the
# right one first 24 times, nomic 22, the builtin 7. It also knows 100 languages.
OLLAMA_MODEL = "embeddinggemma:300m-qat-q8_0"
_OLLAMA_MODELS = ("embeddinggemma", "nomic-embed-text")
FASTEMBED_MODEL = "BAAI/bge-small-en-v1.5"


def _setting(key: str, default):
    try:
        from memory.config_manager import get_plugin_setting
        v = get_plugin_setting(NAMESPACE, key, default)
        return default if v in (None, "") else v
    except Exception:
        return default


def _h(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]


# ── builtin: hashed lexical features, always available ───────────────────────
_WORD = re.compile(r"[a-z0-9]+")
_SUFFIX = re.compile(r"(ings?|ed|es|s|ly)$")
_STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "was", "my",
         "me", "i", "you", "your", "it", "that", "this", "with", "about", "what", "did", "do",
         "at", "be", "by", "from", "as", "we", "he", "she", "they", "his", "her", "their"}


def _stem(w: str) -> str:
    return _SUFFIX.sub("", w) if len(w) > 4 else w


def _bucket(feature: str) -> int:
    return int.from_bytes(hashlib.blake2b(feature.encode(), digest_size=4).digest(), "little") % BUILTIN_DIM


@lru_cache(maxsize=20000)
def _builtin_sparse(text: str) -> tuple[np.ndarray, np.ndarray]:
    """The few buckets a text fills. About 1 KB each, so the memory and the log stay in reach
    between searches: hashing them again for every question took a third of a second."""
    v = builtin_vector(text)
    idx = np.flatnonzero(v)
    return idx.astype(np.int32), v[idx]


def _builtin_sims(query: str, docs: list[str]) -> np.ndarray:
    q = builtin_vector(query)
    rows = [_builtin_sparse(t) for t in docs]
    owner = np.repeat(np.arange(len(rows)), [len(i) for i, _v in rows])
    hits = q[np.concatenate([i for i, _v in rows])] * np.concatenate([v for _i, v in rows])
    return np.bincount(owner, weights=hits, minlength=len(rows))


def builtin_vector(text: str) -> np.ndarray:
    v = np.zeros(BUILTIN_DIM, dtype=np.float32)
    words = [_stem(w) for w in _WORD.findall((text or "").lower().replace("_", " "))]
    content = [w for w in words if w not in _STOP]
    for w in content:
        v[_bucket("w:" + w)] += 2.0
        padded = f"#{w}#"
        for i in range(len(padded) - 2):
            v[_bucket("c:" + padded[i:i + 3])] += 0.5
    for a, b in zip(content, content[1:]):
        v[_bucket(f"b:{a}_{b}")] += 1.0
    v = np.log1p(v)
    n = float(np.linalg.norm(v))
    return v / n if n else v


class _Builtin:
    name = "builtin"

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.stack([builtin_vector(t) for t in texts]) if texts else np.zeros((0, BUILTIN_DIM))


class _FastEmbed:
    name = "fastembed"

    def __init__(self):
        from fastembed import TextEmbedding           # optional: pip install fastembed
        self._m = TextEmbedding(str(_setting("fastembed_model", FASTEMBED_MODEL)))
        self.name = "fastembed:" + str(_setting("fastembed_model", FASTEMBED_MODEL))

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.asarray(list(self._m.embed(texts)), dtype=np.float32)


class _Ollama:
    def __init__(self):
        import httpx
        self.url = str(_setting("ollama_url", OLLAMA_URL)).rstrip("/")
        # Straight to it: a proxy set for the whole PC can't reach a server on this one.
        self._http = httpx.Client(timeout=60, trust_env=not re.search(r"//(127\.|localhost)", self.url))
        self.model = str(_setting("ollama_model", "")) or self._installed()
        self.name = "ollama:" + self.model
        self._gemma = "embeddinggemma" in self.model
        self.embed(["ping"])                          # fails here, not mid-search

    def _installed(self) -> str:
        r = self._http.get(f"{self.url}/api/tags")
        r.raise_for_status()
        have = [str(m.get("name") or "") for m in r.json().get("models") or []]
        for want in _OLLAMA_MODELS:
            for name in have:
                if name.split("/")[-1].startswith(want):
                    return name
        raise LookupError("no embedding model in Ollama")

    def _embed(self, texts: list[str]) -> np.ndarray:
        r = self._http.post(f"{self.url}/api/embed", json={"model": self.model, "input": texts})
        r.raise_for_status()
        return np.asarray(r.json()["embeddings"], dtype=np.float32)

    # EmbeddingGemma is trained to be told which side of the search a text is on.
    def embed(self, texts: list[str]) -> np.ndarray:
        return self._embed([f"title: none | text: {t}" for t in texts] if self._gemma else texts)

    def query(self, text: str) -> np.ndarray:
        return self._embed([f"task: search result | query: {text}" if self._gemma else text])


# ── choosing and warming the engine ──────────────────────────────────────────
_engine = None
_engine_lock = threading.Lock()
_warming = False
_last_try = 0.0
_RETRY_SECONDS = 600
_why = "builtin (no semantic engine tried yet)"


def _load_best() -> None:
    global _engine, _warming, _why
    want = str(_setting("engine", "auto")).lower()
    tried = []
    order = {"fastembed": ["fastembed"], "ollama": ["ollama"], "builtin": []}.get(
        want, ["fastembed", "ollama"])
    for name in order:
        try:
            eng = _FastEmbed() if name == "fastembed" else _Ollama()
            with _engine_lock:
                _engine = eng
            _why = eng.name
            print(f"[Memory] semantic recall: {eng.name}")
            break
        except Exception as e:
            tried.append(f"{name}: {type(e).__name__}")
    else:
        _why = "builtin" + (f" ({'; '.join(tried)})" if tried else "")
    _warming = False


def warm() -> None:
    """Start loading the best engine in the background (no-op when loaded or recently failed)."""
    global _warming, _last_try
    if _engine is not None or _warming or time.time() - _last_try < _RETRY_SECONDS:
        return
    _warming, _last_try = True, time.time()
    threading.Thread(target=_load_best, name="memory-embed-warm", daemon=True).start()


def engine():
    warm()
    with _engine_lock:
        return _engine or _BUILTIN


def engine_name() -> str:
    e = engine()
    return e.name if e is not _BUILTIN else _why


_BUILTIN = _Builtin()


# ── the cache: {engine: {hash: vector}} on disk, per computer ────────────────
_cache: dict[str, dict[str, np.ndarray]] = {}
_cache_lock = threading.Lock()


def _safe(name: str) -> str:
    return re.sub(r"[^\w.-]+", "_", name)


def _cache_path(name: str) -> Path:
    return CACHE_DIR / (_safe(name) + ".npz")


def _cache_for(name: str) -> dict[str, np.ndarray]:
    name = _safe(name)
    with _cache_lock:
        if name not in _cache:
            store: dict[str, np.ndarray] = {}
            p = _cache_path(name)
            if p.exists():
                try:
                    with np.load(p) as z:
                        keys = json.loads(str(z["keys"]))
                        for k, row in zip(keys, z["vecs"]):
                            store[k] = row
                except Exception as e:
                    print(f"[Memory] embedding cache unreadable, rebuilding: {e}")
            _cache[name] = store
        return _cache[name]


def _save_cache(name: str) -> None:
    name = _safe(name)
    store = _cache.get(name) or {}
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        keys = list(store)
        vecs = np.stack([store[k] for k in keys]) if keys else np.zeros((0, 1), np.float32)
        tmp = _cache_path(name).with_suffix(".tmp.npz")
        np.savez_compressed(tmp, keys=json.dumps(keys), vecs=vecs)
        tmp.replace(_cache_path(name))
    except Exception as e:
        print(f"[Memory] could not save embedding cache: {e}")


def vectors(texts: list[str], eng=None) -> np.ndarray:
    """One normalised vector per text, from the cache where possible."""
    eng = eng or engine()
    if eng is _BUILTIN:                         # cheaper to compute than to cache
        return eng.embed(texts)
    store = _cache_for(eng.name)
    missing = [t for t in dict.fromkeys(texts) if _h(t) not in store]
    if missing:
        try:
            for i in range(0, len(missing), 64):
                chunk = missing[i:i + 64]
                for t, v in zip(chunk, eng.embed(chunk)):
                    n = float(np.linalg.norm(v))
                    store[_h(t)] = (v / n if n else v).astype(np.float32)
        except Exception as e:
            print(f"[Memory] {eng.name} failed ({e}); using builtin for this search")
            return _BUILTIN.embed(texts)
        with _cache_lock:
            _save_cache(eng.name)
    return np.stack([store[_h(t)] for t in texts]) if texts else np.zeros((0, 1))


def query_vector(text: str, eng) -> np.ndarray:
    """A question as a 1-row matrix. Some models want to know it is one."""
    if not hasattr(eng, "query"):
        return vectors([text], eng)
    try:
        v = eng.query(text)
        return v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-9)
    except Exception as e:
        print(f"[Memory] {eng.name} failed ({e}); using builtin for this search")
        return _BUILTIN.embed([text])


def retry() -> None:
    """Look for a better engine now: one was just installed."""
    global _last_try
    _last_try = 0.0
    warm()


def uncached(texts: list[str], eng=None) -> list[str]:
    eng = eng or engine()
    if eng is _BUILTIN:
        return []
    store = _cache_for(eng.name)
    return [t for t in dict.fromkeys(texts) if _h(t) not in store]


def prefill(texts: list[str]) -> None:
    """Embed texts on a background thread so a later search finds them cached."""
    eng = engine()
    if eng is _BUILTIN or not texts:
        return
    threading.Thread(target=lambda: vectors(list(texts), eng), name="memory-embed-fill",
                     daemon=True).start()


def similarities(query: str, docs: list[str], max_new: int | None = None) -> np.ndarray:
    """How related each doc is to `query`, 0 (noise) .. 1 (same thing), in doc order.

    `max_new` bounds the work one search may do: when more docs than that have no cached
    vector yet, this search uses builtin and the rest are embedded in the background, so the
    next search is semantic. Keeps a tool call within a few seconds on a first run."""
    if not docs or not (query or "").strip():
        return np.zeros(len(docs))
    eng = engine()
    if max_new is not None and eng is not _BUILTIN:
        todo = uncached(docs, eng)
        if len(todo) > max_new:
            prefill(todo)
            eng = _BUILTIN
    if eng is _BUILTIN:
        return _rescale(_builtin_sims(query, docs), _floor(eng))
    q = query_vector(query, eng)
    d = vectors(docs, eng)
    floor = _floor(eng)
    if q.shape[1] != d.shape[1]:                # engine fell back mid-call
        q, d, floor = _BUILTIN.embed([query]), _BUILTIN.embed(docs), _floor(_BUILTIN)
    return _rescale((d @ q[0]).astype(float), floor)


def _rescale(sims: np.ndarray, floor: float) -> np.ndarray:
    return np.clip((sims - floor) / (1.0 - floor), 0.0, 1.0)


# Cosine below which a match is noise. It differs by engine: the builtin hashes score
# unrelated texts near 0, while embedding models never go that low (bge-small rarely below
# 0.5 even for nonsense). similarities() returns relevance rescaled from this floor to 1.
_FLOORS = {"builtin": 0.18, "fastembed": 0.62, "ollama": 0.52, "embeddinggemma": 0.36}


def _floor(eng) -> float:
    custom = _setting("relevance_floor", None)
    if custom not in (None, ""):
        try:
            return float(custom)
        except (TypeError, ValueError):
            pass
    if "embeddinggemma" in eng.name:
        return _FLOORS["embeddinggemma"]
    return _FLOORS.get(eng.name.split(":")[0], 0.5)


def forget_texts(texts: list[str]) -> int:
    """Drop the cached vectors of these texts from every engine's cache (forget on request)."""
    _builtin_sparse.cache_clear()
    hashes = {_h(t) for t in texts}
    dropped = 0
    names = {p.stem for p in CACHE_DIR.glob("*.npz")} if CACHE_DIR.exists() else set()
    for name in names | {_safe(n) for n in _cache}:
        store = _cache_for(name)
        gone = [h for h in hashes if h in store]
        for h in gone:
            del store[h]
        if gone:
            dropped += len(gone)
            with _cache_lock:
                _save_cache(name)
    return dropped
