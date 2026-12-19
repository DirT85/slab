"""Viewer-triggered, sampled Pump launch discovery on a tiny public-RPC budget.

No background process exists. One request can poll at most once per 30 seconds across API
workers; absent viewers, this module makes zero upstream calls. This is a sample, not a
complete launch index.
"""
from __future__ import annotations

import json
import time

from . import forensics, index, launch, store
from .budget import ProviderBudget, QuotaExceeded
from .providers.solana_rpc import DEFAULT_URL, SolanaRPC
from .providers.helius_optional import HeliusOptional, _key, opted_in
from .router import NoProvider, Router, use_router

PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
POLL_SECONDS = 30
BACKOFF_SECONDS = 300
SIGNATURE_SAMPLE = 30
DECODE_SAMPLE = 2
MAX_TX_FOR_FLAGS = 200


def _db():
    c = store.conn()
    c.execute("CREATE TABLE IF NOT EXISTS live_feed_state (id INTEGER PRIMARY KEY CHECK(id=1), "
              "next_poll REAL NOT NULL DEFAULT 0, paused_until REAL NOT NULL DEFAULT 0, "
              "last_request REAL NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'ready', "
              "reason TEXT NOT NULL DEFAULT '', sampled_txs INTEGER NOT NULL DEFAULT 0)")
    c.execute("INSERT OR IGNORE INTO live_feed_state(id) VALUES(1)")
    c.execute("CREATE TABLE IF NOT EXISTS live_feed_mints (mint TEXT PRIMARY KEY, creator TEXT NOT NULL, "
              "slot INTEGER, created_at INTEGER, source_tx TEXT NOT NULL, seen_at REAL NOT NULL, "
              "analysis_status TEXT NOT NULL DEFAULT 'not analysed', signals_json TEXT NOT NULL DEFAULT '[]', "
              "coverage TEXT NOT NULL DEFAULT '')")
    return c


class FeedBudget:
    """A 5% slice plus a persistent cross-process one-call-per-second reservation."""

    def __init__(self, original: ProviderBudget):
        self.original = original
        # The persisted last_request reservation below enforces 1/s across processes;
        # this bucket only supplies the daily cap and never sleeps under SQLite's write lock.
        self.slice = ProviderBudget("launch_feed", rate_per_s=100, burst=100,
                                    daily_calls=max(1, int(original.daily_calls * 0.05)), stop_at=original.stop_at)

    def spend(self, method: str, credits: float = 0):
        c = _db()
        while True:
            c.execute("BEGIN IMMEDIATE")
            last = c.execute("SELECT last_request FROM live_feed_state WHERE id=1").fetchone()[0]
            delay = max(0, 1.0 - (time.time() - last))
            if delay:
                c.execute("COMMIT")
                time.sleep(delay)
                continue
            # Reserve both budgets before an upstream attempt. The small slice is
            # counted even if the shared provider refuses; this errs toward safety.
            try:
                self.slice.spend(method)
                self.original.spend(method, credits)
                c.execute("UPDATE live_feed_state SET last_request=? WHERE id=1", (time.time(),))
                c.execute("COMMIT")
                return
            except Exception:
                c.execute("ROLLBACK")
                raise

    def remaining(self):
        return self.original.remaining()

    def used(self):
        return self.original.used()


_router: Router | None = None


def feed_router() -> Router:
    global _router
    if _router is None:
        public = SolanaRPC(url=DEFAULT_URL)  # ignore SLAB_SOLANA_RPC; feed cannot target a keyed endpoint
        public.budget = FeedBudget(public.budget)
        _router = Router(rpc_providers=[public])  # never includes Helius in rpc providers
    return _router


def _reserve(now: float) -> bool:
    c = _db()
    c.execute("BEGIN IMMEDIATE")
    try:
        next_poll, paused = c.execute("SELECT next_poll,paused_until FROM live_feed_state WHERE id=1").fetchone()
        if now < max(next_poll, paused):
            c.execute("COMMIT")
            return False
        c.execute("UPDATE live_feed_state SET next_poll=? WHERE id=1", (now + POLL_SECONDS,))
        c.execute("COMMIT")
        return True
    except Exception:
        c.execute("ROLLBACK")
        raise


def _set_state(state: str, reason: str = "", paused_until: float = 0, sampled: int = 0):
    _db().execute("UPDATE live_feed_state SET state=?,reason=?,paused_until=?,sampled_txs=sampled_txs+? WHERE id=1",
                  (state, reason, paused_until, sampled))


HELIUS_FEED_EVERY_S = 300      # Helius create-scan at most every 5 min ...
HELIUS_FEED_DAILY_SCANS = 120  # ... and ~1,440 credits/day, so scans/holders keep the rest
_helius_feed = {"last": 0.0, "day": "", "count": 0}


def _helius_feed_ok(now: float) -> bool:
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    if _helius_feed["day"] != day:
        _helius_feed.update(day=day, count=0)
    if now - _helius_feed["last"] < HELIUS_FEED_EVERY_S or _helius_feed["count"] >= HELIUS_FEED_DAILY_SCANS:
        return False
    _helius_feed["last"] = now
    _helius_feed["count"] += 1
    return True


def _poll(now: float):
    from .router import get_router
    signatures = None
    if opted_in() and _helius_feed_ok(now):
        try:
            response = HeliusOptional().http("parsedEventsScan",
                "https://mainnet.helius-rpc.com/v1/parsed-events/scan?api-key=" + _key(), json={
                    "address": PUMP_PROGRAM,
                    "match": {"programs": [{"programId": PUMP_PROGRAM, "instructions": ["create", "create_v2"]}]},
                    "time": {"gte": int(now) - 600}, "limit": DECODE_SAMPLE,
                    "returnShape": "signatures", "budget": {"maxScannedTransactions": 2000}})
            body = response.json()
            if isinstance(body.get("data"), list):
                signatures = body["data"]
        except Exception:
            pass  # public sample remains available when the optional provider fails
    if signatures is None:
        signatures, _ = get_router().rpc_call("getSignaturesForAddress",
            [PUMP_PROGRAM, {"limit": SIGNATURE_SAMPLE, "commitment": "confirmed"}])
    sampled = 0
    for item in signatures[:DECODE_SAMPLE]:
        if item.get("err") is not None:
            continue
        tx, details, _ = index.get_tx(item["signature"])
        if tx is None:
            continue
        sampled += 1
        for mint in forensics._mints_created(tx):
            creator = details.get("fee_payer") or "unknown"
            created = tx.get("blockTime") or int(now)
            c = _db()
            c.execute("INSERT OR IGNORE INTO live_feed_mints(mint,creator,slot,created_at,source_tx,seen_at) "
                      "VALUES(?,?,?,?,?,?)", (mint, creator, tx.get("slot"), created, item["signature"], now))
            if now - created >= 600 or now < created:
                continue
            # The probe is bounded to 200 signatures. A full page means the
            # creation window is not cheap enough for this small feed.
            count, _ = index.signatures(mint, limit=MAX_TX_FOR_FLAGS)
            if len(count) >= MAX_TX_FOR_FLAGS:
                c.execute("UPDATE live_feed_mints SET coverage=? WHERE mint=?",
                          ("200+ mint transactions; early-buyer flags skipped", mint))
                continue
            answer = launch.early_buyers(mint, first_n_tx=20)
            c.execute("UPDATE live_feed_mints SET analysis_status=?,signals_json=?,coverage=? WHERE mint=?",
                      (answer.status, json.dumps(answer.data.get("signals", [])), answer.coverage, mint))
    _set_state("ready", sampled=sampled)


def view(limit: int = 20, now: float | None = None) -> dict:
    """Read the local feed; a viewer request may advance one shared poll."""
    if not 1 <= limit <= 50:
        raise ValueError("limit must be 1–50")
    now = time.time() if now is None else now
    if _reserve(now):
        try:
            with use_router(feed_router()):
                _poll(now)
        except (NoProvider, QuotaExceeded) as exc:
            reason = str(exc)[:240]
            if "429" in reason:
                _set_state("paused", "public RPC returned 429; retrying in 5 minutes", now + BACKOFF_SECONDS)
            elif "budget" in reason or "quota" in reason:
                _set_state("paused until tomorrow (free quota)", "feed's 5% public RPC budget spent",
                           (int(now // 86400) + 1) * 86400)
            else:
                _set_state("paused", reason, now + POLL_SECONDS)
    c = _db()
    state = c.execute("SELECT state,reason,paused_until,sampled_txs FROM live_feed_state WHERE id=1").fetchone()
    rows = c.execute("SELECT mint,creator,slot,created_at,source_tx,seen_at,analysis_status,signals_json,coverage "
                     "FROM live_feed_mints ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    from .token_meta import token_meta_batch
    metadata = token_meta_batch([r[0] for r in rows], rpc_fallback_limit=1) if rows else {}
    return {"status": state[0], "reason": state[1], "paused_until": state[2],
            "sampled_txs": state[3], "coverage": f"at most {DECODE_SAMPLE} Pump create matches from a 2,000-transaction Helius scan when enabled; otherwise {DECODE_SAMPLE} of the latest {SIGNATURE_SAMPLE} public RPC transactions per poll",
            "launches": [{"mint": r[0], "creator": r[1], "slot": r[2], "time": r[3],
                          "source_tx": r[4], "seen_at": r[5], "analysis_status": r[6],
                          "signals": json.loads(r[7]), "coverage": r[8], "token_meta": metadata.get(r[0])} for r in rows]}
