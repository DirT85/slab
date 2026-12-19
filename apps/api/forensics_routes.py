"""Public, read-only holder relationship graph with the shared chain client limit."""
from fastapi import APIRouter, Query, Request

from apps.api.chain_routes import _addr, _limit
from packages.chain.graph import holder_graph
from packages.chain.launch import early_buyers
from packages.chain.live_launches import view as live_launch_view

router = APIRouter(prefix="/chain", tags=["forensics"])


@router.get("/launches")
def live_launches(request: Request, limit: int = Query(20, ge=1, le=50)):
    _limit(request)
    return live_launch_view(limit)


@router.get("/graph/{mint}")
def graph(request: Request, mint: str, max_holders: int = Query(20, ge=1, le=20)):
    _limit(request)
    return holder_graph(_addr(mint), max_holders=max_holders).to_dict()


@router.get("/launch/{mint}")
def launch(request: Request, mint: str, first_n_tx: int = Query(150, ge=1, le=150)):
    _limit(request)
    return early_buyers(_addr(mint), first_n_tx=first_n_tx).to_dict()
