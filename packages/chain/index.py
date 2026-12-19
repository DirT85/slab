"""SLAB's own growing Solana index (targeted, not chain-wide).

Every fetched transaction is stored once (dedup by signature) with its source and fetch time,
then decoded into: accounts touched, SOL transfers (incl. inner instructions) and per-owner
token balance changes. Wallet sync state records how far back we've reached, so a wallet's
history is extended incrementally and survives restarts.
"""
from __future__ import annotations

import json
import time
import zlib
from decimal import Decimal

from . import store
from .router import get_router

SYSTEM_PROGRAM = "11111111111111111111111111111111"


def _decode(sig: str, tx: dict) -> dict:
    msg = tx["transaction"]["message"]
    keys = [k["pubkey"] if isinstance(k, dict) else k for k in msg["accountKeys"]]
    meta = tx.get("meta") or {}
    transfers = []
    ixs = list(msg.get("instructions", []))
    for inner in meta.get("innerInstructions") or []:
        ixs.extend(inner.get("instructions", []))
    for i, ix in enumerate(ixs):
        p = ix.get("parsed")
        if ix.get("programId") == SYSTEM_PROGRAM and isinstance(p, dict) and p.get("type") in ("transfer", "transferWithSeed", "createAccount"):
            info = p["info"]
            transfers.append({"ix": i, "source": info.get("source"), "destination": info.get("destination") or info.get("newAccount"),
                              "lamports": int(info.get("lamports", 0))})
    changes: dict[tuple[str, str], Decimal] = {}
    for sign, key in ((-1, "preTokenBalances"), (1, "postTokenBalances")):
        for b in meta.get(key) or []:
            owner, mint = b.get("owner"), b.get("mint")
            amt = Decimal(b["uiTokenAmount"].get("uiAmountString") or "0")
            if owner and mint:
                changes[(owner, mint)] = changes.get((owner, mint), Decimal(0)) + sign * amt
    return {"keys": keys, "fee_payer": keys[0] if keys else None, "fee": meta.get("fee"), "err": meta.get("err") is not None,
            "transfers": transfers, "token_changes": [(o, m, str(d)) for (o, m), d in changes.items() if d != 0]}


def get_tx(sig: str) -> tuple[dict | None, dict | None, str]:
    """Return (raw tx, decoded, source). Served from the local index when we already have it."""
    c = store.conn()
    r = c.execute("SELECT raw, source FROM txs WHERE signature=?", (sig,)).fetchone()
    if r and r[0]:
        store.bump("index_hits")
        tx = json.loads(zlib.decompress(r[0]))
        return tx, _decode(sig, tx), f"local_index (from {r[1]})"
    tx, src = get_router().rpc_call("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1,
                                                             "commitment": "confirmed"}])
    if tx is None:
        return None, None, src
    d = record_tx(sig, tx, src)
    return tx, d, src


def record_tx(sig: str, tx: dict, src: str) -> dict:
    """Persist a verified parsed transaction once, including Helius fallbacks."""
    d = _decode(sig, tx)
    c = store.conn()
    c.execute("BEGIN")
    try:
        inserted = c.execute("INSERT OR IGNORE INTO txs(signature,slot,block_time,fee_payer,fee,err,source,fetched_at,raw) VALUES(?,?,?,?,?,?,?,?,?)",
                  (sig, tx.get("slot"), tx.get("blockTime"), d["fee_payer"], d["fee"], int(d["err"]), src, time.time(),
                   zlib.compress(json.dumps(tx).encode()))).rowcount
        c.executemany("INSERT OR IGNORE INTO tx_accounts(signature,address) VALUES(?,?)", [(sig, k) for k in d["keys"]])
        c.executemany("INSERT OR IGNORE INTO sol_transfers(signature,ix,source,destination,lamports,block_time) VALUES(?,?,?,?,?,?)",
                      [(sig, t["ix"], t["source"], t["destination"], t["lamports"], tx.get("blockTime")) for t in d["transfers"]])
        c.executemany("INSERT OR IGNORE INTO token_changes(signature,owner,mint,delta,block_time) VALUES(?,?,?,?,?)",
                      [(sig, o, m, dl, tx.get("blockTime")) for o, m, dl in d["token_changes"]])
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise
    if inserted:
        store.bump("indexed_txs")
    return d


def signatures(address: str, before: str | None = None, limit: int = 1000) -> tuple[list[dict], str]:
    opts = {"limit": limit, "commitment": "confirmed"}
    if before:
        opts["before"] = before
    return get_router().rpc_call("getSignaturesForAddress", [address, opts])


def walk_to_oldest(address: str, max_pages: int = 5) -> dict:
    """Page backwards through a wallet's signatures (1000 per page), resuming from the saved
    oldest point. Returns the oldest signature reached and whether it is the true start."""
    c = store.conn()
    row = c.execute("SELECT oldest_sig, reached_start, tx_count, newest_sig FROM wallet_sync WHERE address=?", (address,)).fetchone()
    oldest, reached, count, newest = (row or (None, 0, 0, None))
    pages, src = 0, ""
    while not reached and pages < max_pages:
        page, src = signatures(address, before=oldest)
        pages += 1
        if not page:
            reached = 1
            break
        if newest is None:
            newest = page[0]["signature"]
        oldest = page[-1]["signature"]
        count += len(page)
        if len(page) < 1000:
            reached = 1
    c.execute("INSERT OR REPLACE INTO wallet_sync(address,newest_sig,oldest_sig,reached_start,tx_count,updated_at) VALUES(?,?,?,?,?,?)",
              (address, newest, oldest, reached, count, time.time()))
    return {"oldest_sig": oldest, "reached_start": bool(reached), "signatures_seen": count, "pages_fetched": pages, "source": src}


def summary() -> dict:
    c = store.conn()
    n, lo, hi = c.execute("SELECT COUNT(*), MIN(block_time), MAX(block_time) FROM txs").fetchone()
    wallets = c.execute("SELECT COUNT(*) FROM wallet_sync").fetchone()[0]
    fmt = lambda t: time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t)) if t else None  # noqa: E731
    return {"indexed_transactions": n, "earliest": fmt(lo), "latest": fmt(hi), "tracked_wallets": wallets,
            "db_bytes": store.size_bytes(), "index_hits": store.stat("index_hits")}
