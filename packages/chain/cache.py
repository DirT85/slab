"""Collect once, answer many times.

get_or_fetch(key, ttl, fetch):
  fresh hit          -> cached value, no upstream call
  same key in flight -> wait for that one call (coalescing), don't start another
  miss               -> one upstream call; on failure serve the stale copy if we have one
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable

from . import store

_inflight: dict[str, threading.Event] = {}
_recent: dict[str, tuple[Any, float, float]] = {}  # key -> (value, stored_at, expires_at), set before a leader lets go
_lock = threading.Lock()


class Cached:
    def __init__(self, value: Any, stored_at: float, cached: bool, stale: bool = False, error: str = ""):
        self.value, self.stored_at, self.cached, self.stale, self.error = value, stored_at, cached, stale, error


def _mk(key: str) -> str:
    """In-memory copies are per database file, like the cache table itself."""
    return f"{store.db_path()}|{key}"


def _read(key: str):
    r = store.conn().execute("SELECT value, stored_at, expires_at FROM cache WHERE key=?", (key,)).fetchone()
    return (json.loads(r[0]), r[1], r[2]) if r else None


def _write(key: str, value: Any, ttl: float, source: str) -> float:
    now = time.time()
    store.conn().execute("INSERT OR REPLACE INTO cache(key,value,stored_at,expires_at,source) VALUES(?,?,?,?,?)",
                         (key, json.dumps(value), now, now + ttl, source))
    return now


def get_or_fetch(key: str, ttl: float, fetch: Callable[[], Any], source: str = "") -> Cached:
    hit = _read(key)
    if hit and hit[2] > time.time():
        store.bump("cache_hits")
        return Cached(hit[0], hit[1], cached=True)
    with _lock:
        ev = _inflight.get(key)
        leader = ev is None
        if leader:
            # another leader may have finished between our first read and taking the lock
            hit = _recent.get(_mk(key)) or _read(key)
            if hit and hit[2] > time.time():
                store.bump("cache_hits")
                return Cached(hit[0], hit[1], cached=True)
            ev = _inflight[key] = threading.Event()
    if not leader:
        ev.wait(timeout=60)
        hit = _recent.get(_mk(key)) or _read(key)
        if hit:
            store.bump("cache_hits")
            store.bump("coalesced")
            return Cached(hit[0], hit[1], cached=True, stale=hit[2] <= time.time())
        # leader failed: fall through and report like a miss with no data
        return Cached(None, 0, cached=False, error="upstream fetch failed")
    try:
        store.bump("cache_misses")
        try:
            value = fetch()
        except Exception as e:
            if hit:  # stale but honest beats nothing
                store.bump("stale_served")
                return Cached(hit[0], hit[1], cached=True, stale=True, error=str(e)[:200])
            raise
        at = _write(key, value, ttl, source)
        with _lock:
            _recent[_mk(key)] = (value, at, at + ttl)
            if len(_recent) > 2000:
                for k in [k for k, v in _recent.items() if v[2] <= time.time()]:
                    _recent.pop(k, None)
        return Cached(value, at, cached=False)
    finally:
        with _lock:
            _inflight.pop(key, None)
        ev.set()


def clear_memory() -> None:
    """Forget the in-memory copies (tests, or after editing the cache table by hand)."""
    with _lock:
        _recent.clear()


def hit_rate() -> dict:
    h, m = store.stat("cache_hits"), store.stat("cache_misses")
    return {"hits": h, "misses": m, "coalesced": store.stat("coalesced"), "stale_served": store.stat("stale_served"),
            "hit_rate": round(h / (h + m), 3) if h + m else None}
