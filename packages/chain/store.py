"""One SQLite file (WAL) for cache, quotas and the local index. Path: $SLAB_CHAIN_DB or run/chain.db."""
from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

from packages.common import RUN_DIR

SCHEMA = """
CREATE TABLE IF NOT EXISTS cache (
  key TEXT PRIMARY KEY, value TEXT NOT NULL, stored_at REAL NOT NULL, expires_at REAL NOT NULL, source TEXT);
CREATE TABLE IF NOT EXISTS usage (
  provider TEXT NOT NULL, day TEXT NOT NULL, method TEXT NOT NULL, calls INTEGER NOT NULL DEFAULT 0,
  credits REAL NOT NULL DEFAULT 0, PRIMARY KEY (provider, day, method));
CREATE TABLE IF NOT EXISTS client_usage (
  client TEXT NOT NULL, window_start REAL NOT NULL, calls INTEGER NOT NULL, PRIMARY KEY (client));
CREATE TABLE IF NOT EXISTS stats (name TEXT PRIMARY KEY, value INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS txs (
  signature TEXT PRIMARY KEY, slot INTEGER, block_time INTEGER, fee_payer TEXT, fee INTEGER,
  err INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL, fetched_at REAL NOT NULL, raw BLOB);
CREATE INDEX IF NOT EXISTS txs_time ON txs(block_time);
CREATE TABLE IF NOT EXISTS tx_accounts (
  signature TEXT NOT NULL, address TEXT NOT NULL, PRIMARY KEY (signature, address));
CREATE INDEX IF NOT EXISTS tx_accounts_addr ON tx_accounts(address);
CREATE TABLE IF NOT EXISTS sol_transfers (
  signature TEXT NOT NULL, ix INTEGER NOT NULL, source TEXT, destination TEXT, lamports INTEGER,
  block_time INTEGER, PRIMARY KEY (signature, ix));
CREATE INDEX IF NOT EXISTS sol_dst ON sol_transfers(destination);
CREATE TABLE IF NOT EXISTS token_changes (
  signature TEXT NOT NULL, owner TEXT NOT NULL, mint TEXT NOT NULL, delta TEXT NOT NULL,
  block_time INTEGER, PRIMARY KEY (signature, owner, mint));
CREATE TABLE IF NOT EXISTS wallet_sync (
  address TEXT PRIMARY KEY, newest_sig TEXT, oldest_sig TEXT, reached_start INTEGER NOT NULL DEFAULT 0,
  tx_count INTEGER NOT NULL DEFAULT 0, updated_at REAL);
CREATE TABLE IF NOT EXISTS helius_spend (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, day TEXT NOT NULL, month TEXT NOT NULL,
  method TEXT NOT NULL, investigation TEXT NOT NULL, credits INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS helius_spend_day ON helius_spend(day);
CREATE INDEX IF NOT EXISTS helius_spend_month ON helius_spend(month);
CREATE TABLE IF NOT EXISTS helius_warnings (
  period TEXT NOT NULL, budget TEXT NOT NULL, threshold INTEGER NOT NULL, message TEXT NOT NULL,
  sent_at REAL, PRIMARY KEY(period,budget,threshold));
CREATE TABLE IF NOT EXISTS helius_account_usage (
  id INTEGER PRIMARY KEY CHECK (id=1), checked_at REAL NOT NULL, verified INTEGER NOT NULL,
  credits_limit INTEGER, credits_used INTEGER, credits_remaining INTEGER, billing_end TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS helius_ledger_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

_local = threading.local()
_init_lock = threading.Lock()
_inited: set[str] = set()


def db_path() -> Path:
    return Path(os.environ.get("SLAB_CHAIN_DB", RUN_DIR / "chain.db"))


def conn() -> sqlite3.Connection:
    """One connection per thread (FastAPI runs sync routes in a thread pool)."""
    p = str(db_path())
    c = getattr(_local, "conns", {}).get(p)
    if c is None:
        Path(p).parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(p, timeout=10, isolation_level=None, check_same_thread=True)
        c.execute("PRAGMA busy_timeout=10000")
        with _init_lock:  # switching to WAL + creating tables needs a write lock: do it once, serially
            if p not in _inited:
                c.execute("PRAGMA journal_mode=WAL")
                c.executescript(SCHEMA)
                _inited.add(p)
        c.execute("PRAGMA synchronous=NORMAL")
        if not hasattr(_local, "conns"):
            _local.conns = {}
        _local.conns[p] = c
    return c


def bump(name: str, n: int = 1) -> None:
    conn().execute("INSERT INTO stats(name,value) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=value+?", (name, n, n))


def stat(name: str) -> int:
    r = conn().execute("SELECT value FROM stats WHERE name=?", (name,)).fetchone()
    return r[0] if r else 0


def size_bytes() -> int:
    p = db_path()
    return sum(f.stat().st_size for f in [p, Path(str(p) + "-wal")] if f.exists())
