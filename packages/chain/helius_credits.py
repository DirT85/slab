"""Helius credit ledger shared by API and Telegram processes through chain SQLite.

SLAB allocations are hard limits, not claims about the Helius account plan. When
an Admin API project ID is configured, the remaining included account balance
also gates spending, with a reserve for other applications using the key.
"""
from __future__ import annotations

import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

import requests

from . import store
from .budget import QuotaExceeded

_investigation: ContextVar[str] = ContextVar("helius_investigation", default="unattributed")
THRESHOLDS = (50, 75, 90)
COSTS = {"getTokenAccounts": 10, "getProgramAccounts": 10,
         "getTransfersByAddress": 10, "getTransactionsForAddress": 10,
         "parseTransactions": 10, "parsedEventsScan": 12, "getAsset": 10, "getAssetBatch": 10}


def config() -> dict:
    return {"monthly_credits": int(os.environ.get("SLAB_HELIUS_MONTHLY_CREDITS", "300000")),
            "daily_credits": int(os.environ.get("SLAB_HELIUS_DAILY_CREDITS", "10000")),
            "requests_per_second": int(os.environ.get("SLAB_HELIUS_RPS", "3")),
            "account_buffer": int(os.environ.get("SLAB_HELIUS_ACCOUNT_BUFFER", "1000")),
            "project_id": os.environ.get("SLAB_HELIUS_PROJECT_ID", "").strip()}


@contextmanager
def investigation(name: str):
    token = _investigation.set(re.sub(r"[^a-zA-Z0-9_:-]", "_", name)[:80])
    try:
        yield
    finally:
        _investigation.reset(token)


def cost(method: str, params=None) -> int:
    if method == "getTransactionsForAddress" and params and len(params) > 1:
        opts = params[1] or {}
        if opts.get("transactionDetails") == "signatures":
            return 10
        return max(10, ((min(int(opts.get("limit", 100)), 1000) + 99) // 100) * 10)
    return COSTS.get(method, 1)


def _periods(now: float) -> tuple[str, str]:
    day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
    return day, day[:7]


def _account_row():
    return store.conn().execute("SELECT checked_at,verified,credits_limit,credits_used,credits_remaining,billing_end,error "
                                "FROM helius_account_usage WHERE id=1").fetchone()


def _migrate_legacy_usage() -> None:
    """Carry forward credits tracked by the older provider budget before first new spend."""
    c = store.conn()
    if c.execute("SELECT 1 FROM helius_ledger_meta WHERE key='legacy_usage_imported'").fetchone():
        return
    c.execute("BEGIN IMMEDIATE")
    try:
        if not c.execute("SELECT 1 FROM helius_ledger_meta WHERE key='legacy_usage_imported'").fetchone():
            rows = c.execute("SELECT day,method,credits FROM usage WHERE provider='helius_optional'").fetchall()
            for day, method, credits in rows:
                n = int(credits or 0)
                if n > 0:
                    stamp = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
                    c.execute("INSERT INTO helius_spend(ts,day,month,method,investigation,credits) VALUES(?,?,?,?,?,?)",
                              (stamp, day, day[:7], method, "legacy", n))
            c.execute("INSERT INTO helius_ledger_meta(key,value) VALUES('legacy_usage_imported','1')")
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise


def refresh_account_usage(force: bool = False) -> dict:
    """Best effort Admin API read; never print the key or response error text."""
    cfg = config()
    row = _account_row()
    if not cfg["project_id"]:
        return {"verified": False, "reason": "SLAB_HELIUS_PROJECT_ID is not configured"}
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,100}", cfg["project_id"]):
        return {"verified": False, "reason": "project ID is invalid"}
    if row and not force and time.time() - row[0] < 300:
        return {"verified": bool(row[1]), "credits_limit": row[2], "credits_used": row[3],
                "credits_remaining": row[4], "billing_end": row[5], "reason": row[6]}
    from .providers.helius_optional import _key
    key = _key()
    if not key:
        return {"verified": False, "reason": "Helius key unavailable"}
    url = f"https://admin-api.helius.xyz/v0/admin/projects/{cfg['project_id']}/usage"
    try:
        response = requests.get(url, params={"api-key": key}, timeout=8)
        response.raise_for_status()
        body = response.json()
        body = body.get("result", body)
        remaining, used = int(body["creditsRemaining"]), int(body["creditsUsed"])
        subscription = body.get("subscriptionDetails") or {}
        limit = int(subscription.get("creditsLimit", remaining + used))
        end = (subscription.get("billingCycle") or {}).get("end")
        result = {"verified": True, "credits_limit": limit, "credits_used": used,
                  "credits_remaining": remaining, "billing_end": end, "reason": ""}
    except (requests.RequestException, ValueError, KeyError, TypeError):
        result = {"verified": False, "credits_limit": None, "credits_used": None,
                  "credits_remaining": None, "billing_end": None,
                  "reason": "Helius Admin usage unavailable or access not enabled"}
    store.conn().execute("INSERT OR REPLACE INTO helius_account_usage VALUES(1,?,?,?,?,?,?,?)",
                         (time.time(), int(result["verified"]), result["credits_limit"], result["credits_used"],
                          result["credits_remaining"], result["billing_end"], result["reason"]))
    return result


def status(refresh: bool = True, include_breakdown: bool = False) -> dict:
    _migrate_legacy_usage()
    cfg = config()
    account = refresh_account_usage() if refresh else None
    if account is None:
        row = _account_row()
        account = ({"verified": bool(row[1]), "credits_limit": row[2], "credits_used": row[3],
                    "credits_remaining": row[4], "billing_end": row[5], "reason": row[6]} if row else
                   {"verified": False, "reason": "account usage not checked"})
    day, month = _periods(time.time())
    c = store.conn()
    today = int(c.execute("SELECT COALESCE(SUM(credits),0) FROM helius_spend WHERE day=?", (day,)).fetchone()[0])
    requests_today = int(c.execute("SELECT COUNT(*) FROM helius_spend WHERE day=?", (day,)).fetchone()[0])
    this_month = int(c.execute("SELECT COALESCE(SUM(credits),0) FROM helius_spend WHERE month=?", (month,)).fetchone()[0])
    methods = (c.execute("SELECT method,investigation,SUM(credits),COUNT(*) FROM helius_spend WHERE month=? "
                         "GROUP BY method,investigation ORDER BY SUM(credits) DESC LIMIT 30", (month,)).fetchall()
               if include_breakdown else [])
    warnings = [r[0] for r in c.execute("SELECT message FROM helius_warnings WHERE period IN (?,?) ORDER BY threshold", (day, month))]
    from .providers.helius_optional import opted_in
    return {"enabled": opted_in(),
            "allocated_daily": cfg["daily_credits"], "used_daily": today, "requests_today": requests_today,
            "remaining_daily": max(0, cfg["daily_credits"] - today),
            "allocated_monthly": cfg["monthly_credits"], "used_monthly": this_month,
            "remaining_monthly": max(0, cfg["monthly_credits"] - this_month),
            "requests_per_second": cfg["requests_per_second"], "account": account,
            "breakdown": [{"method": m, "investigation": i, "credits": n, "requests": calls}
                          for m, i, n, calls in methods], "warnings": warnings}


def reserve(method: str, credits: int) -> None:
    """Atomically reserve credits and one RPS slot across all SLAB processes."""
    cfg = config()
    _migrate_legacy_usage()
    if credits < 1:
        raise ValueError("credits must be positive")
    account = refresh_account_usage()
    if cfg["project_id"] and not account.get("verified"):
        raise QuotaExceeded("Helius account allowance could not be verified; using public RPC")
    now = time.time()
    day, month = _periods(now)
    c = store.conn()
    c.execute("BEGIN IMMEDIATE")
    try:
        daily = int(c.execute("SELECT COALESCE(SUM(credits),0) FROM helius_spend WHERE day=?", (day,)).fetchone()[0])
        monthly = int(c.execute("SELECT COALESCE(SUM(credits),0) FROM helius_spend WHERE month=?", (month,)).fetchone()[0])
        if daily + credits > cfg["daily_credits"] or monthly + credits > cfg["monthly_credits"]:
            raise QuotaExceeded("SLAB Helius credit allocation exhausted")
        recent = c.execute("SELECT COUNT(*) FROM helius_spend WHERE ts>?", (now - 1,)).fetchone()[0]
        if recent >= cfg["requests_per_second"]:
            raise QuotaExceeded("SLAB Helius request rate limit reached")
        if account.get("verified"):
            checked = _account_row()[0]
            since = int(c.execute("SELECT COALESCE(SUM(credits),0) FROM helius_spend WHERE ts>?", (checked,)).fetchone()[0])
            if account["credits_remaining"] - since - credits < cfg["account_buffer"]:
                raise QuotaExceeded("Helius included account credits near reserve; using public RPC")
        c.execute("INSERT INTO helius_spend(ts,day,month,method,investigation,credits) VALUES(?,?,?,?,?,?)",
                  (now, day, month, method, _investigation.get(), credits))
        c.execute("INSERT INTO usage(provider,day,method,calls,credits) VALUES('helius_optional',?,?,1,?) "
                  "ON CONFLICT(provider,day,method) DO UPDATE SET calls=calls+1,credits=credits+?",
                  (day, method, credits, credits))
        for budget, period, before, after, cap in (("daily", day, daily, daily + credits, cfg["daily_credits"]),
                                                    ("monthly", month, monthly, monthly + credits, cfg["monthly_credits"])):
            for threshold in THRESHOLDS:
                target = cap * threshold / 100
                if before < target <= after:
                    msg = f"SLAB Helius {budget} allocation reached {threshold}% ({after:,}/{cap:,} credits)."
                    c.execute("INSERT OR IGNORE INTO helius_warnings(period,budget,threshold,message) VALUES(?,?,?,?)",
                              (period, budget, threshold, msg))
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise


def pending_warnings() -> list[tuple[str, str, int, str]]:
    return store.conn().execute("SELECT period,budget,threshold,message FROM helius_warnings WHERE sent_at IS NULL "
                                "ORDER BY period,budget,threshold").fetchall()


def mark_warning_sent(period: str, budget: str, threshold: int) -> None:
    store.conn().execute("UPDATE helius_warnings SET sent_at=? WHERE period=? AND budget=? AND threshold=?",
                         (time.time(), period, budget, threshold))


class HeliusBudget:
    """Provider.http adapter; method costs are reserved before every attempt."""
    @property
    def daily_credits(self):
        return config()["daily_credits"]

    def spend(self, method: str, credits: float = 0) -> None:
        reserve(method, int(credits or cost(method)))

    def remaining(self) -> dict:
        s = status(refresh=False)
        return {"calls_used": s["requests_today"],
                "credits_used": s["used_daily"], "credits_cap": s["allocated_daily"],
                "credits_left": s["remaining_daily"], "monthly_credits_left": s["remaining_monthly"]}
