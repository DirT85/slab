"""HTTP routes for SLAB Chain Intelligence. Read-only. Every route is per-client rate limited."""
from __future__ import annotations

import hashlib
import re
import shutil

from fastapi import APIRouter, HTTPException, Query, Request

from packages.chain import ask as ask_mod
from packages.chain import cache, forensics, helius_credits, index, intelligence, metrics, rugcheck, store
from packages.chain.budget import ClientLimiter, QuotaExceeded
from packages.chain.router import NoProvider, get_router, question_rpc_budget

router = APIRouter(prefix="/chain", tags=["chain"])
_limiter = ClientLimiter(per_window=30, window_s=60)
ADDR = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def _client(request: Request) -> str:
    ip = request.client.host if request.client else "?"
    return hashlib.sha256(ip.encode()).hexdigest()[:16]


def _limit(request: Request) -> None:
    try:
        _limiter.check(_client(request))
    except QuotaExceeded as e:
        raise HTTPException(429, str(e))


def _addr(a: str) -> str:
    if not ADDR.match(a):
        raise HTTPException(400, "not a Solana address")
    return a


def _run(fn, *a):
    try:
        return fn(*a).to_dict()
    except QuotaExceeded as e:
        raise HTTPException(429, str(e))


@router.get("/ask")
def chain_ask(request: Request, q: str = Query(..., min_length=2, max_length=500)):
    _limit(request)
    return _run(ask_mod.ask, q)


@router.get("/network")
def chain_network(request: Request):
    _limit(request)
    return _run(metrics.network_activity)


@router.get("/dex-volume")
def chain_dex(request: Request):
    _limit(request)
    return _run(metrics.dex_volume)


@router.get("/wallet/{address}")
def chain_wallet(request: Request, address: str):
    _limit(request)
    return _run(forensics.wallet_history, _addr(address))


@router.get("/account/{address}")
def chain_account(request: Request, address: str):
    """One cached account read, without fetching holder or wallet histories."""
    _limit(request)
    try:
        info = forensics.account_kind(_addr(address))
    except NoProvider as exc:
        raise HTTPException(503, "Account lookup unavailable") from exc
    return {"kind": info["kind"], "lamports": info.get("lamports"),
            "supply": (info.get("parsed") or {}).get("supply"), "source": info.get("source")}


@router.get("/wallet/{address}/funding")
def chain_funding(request: Request, address: str):
    _limit(request)
    return _run(forensics.funding_source, _addr(address))


@router.get("/token/{mint}")
def chain_token(request: Request, mint: str):
    _limit(request)
    return _run(forensics.token_report, _addr(mint))


@router.get("/token/{mint}/rug-check")
def chain_rug_check(request: Request, mint: str, quick: bool = False):
    _limit(request)
    return _run(rugcheck.rug_check, _addr(mint), "", quick)


@router.get("/token/{mint}/moves")
def chain_moves(request: Request, mint: str):
    _limit(request)
    with question_rpc_budget(7):
        return _run(forensics.recent_moves, _addr(mint))


@router.get("/bubble/{mint}")
def chain_bubble(request: Request, mint: str):
    _limit(request)
    return _run(intelligence.bubble_map, _addr(mint))


@router.get("/wallet/{address}/relationships")
def chain_wallet_relationships(request: Request, address: str):
    _limit(request)
    return _run(intelligence.wallet_relationships, _addr(address))


@router.get("/credits")
def chain_credits(request: Request):
    _limit(request)
    return helius_credits.status()


@router.get("/credits/owner")
def chain_credits_owner(request: Request):
    from apps.api.server import _owner_ok
    _owner_ok(request)
    return helius_credits.status(include_breakdown=True)


@router.get("/infrastructure")
def chain_infra():
    disk = shutil.disk_usage(store.db_path().parent)
    return {"providers": get_router().status(), "cache": cache.hit_rate(), "index": index.summary(),
            "helius": helius_credits.status(),
            "disk": {"free_bytes": disk.free, "total_bytes": disk.total},
            "external_costs_usd": {"today": 0.0, "note": "no paid Helius subscription or upgrade is authorized"},
            "proposed_upgrades": []}


@router.get("/examples")
def chain_examples():
    return {"questions": ask_mod.CAN_ANSWER}
