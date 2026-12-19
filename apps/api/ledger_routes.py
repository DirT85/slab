"""GET /ledger/status — progress of SLAB brain uploads to Solana devnet, for the On-chain page.

Reads the progress files written by `scripts/slab ledger-publish` (run/ledger/<upload_id>.json).
Read-only: never touches the chain or the keypair. Piece signatures are summarised into at most
BINS boxes so a 236k-piece upload stays a small response.
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Response

from packages.genesis.rebuild import latest_proof, uploads

router = APIRouter()

BINS = 240
EXPLORER = "https://explorer.solana.com/tx/{sig}?cluster=devnet"


@router.get("/ledger/rebuild")
def ledger_rebuild(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return latest_proof()


def _summary(path: Path) -> dict | None:
    try:
        s = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    confirmed = s.get("confirmed") or {}
    pending = s.get("pending") or {}
    total = int(s.get("piece_count") or 0) or (len(confirmed) + len(pending))
    nb = max(1, min(BINS, total))
    per = -(-total // nb) if total else 1
    bins = [{"from": i * per, "to": min(total, (i + 1) * per) - 1, "done": 0, "sent": 0, "sig": None}
            for i in range(nb) if i * per < total]
    for k, v in confirmed.items():
        b = bins[min(int(k) // per, len(bins) - 1)] if bins else None
        if b is not None:
            b["done"] += 1
            sig = v.get("signature") if isinstance(v, dict) else v
            if b["sig"] is None or int(k) == b["from"]:
                b["sig"] = sig
    for k in pending:
        if bins:
            bins[min(int(k) // per, len(bins) - 1)]["sent"] += 1
    done = len(confirmed)
    status = s.get("status") or ("done" if s.get("registry_address") else "publishing")
    for b in bins:
        b["size"] = b["to"] - b["from"] + 1
        b["link"] = EXPLORER.format(sig=b["sig"]) if b["sig"] else None
    psize = int(s.get("piece_size") or 0)
    gen = s.get("generation") or ""
    return {
        "test": any(w in gen.upper() for w in ("TEST", "SPEED", "TINY", "GENESIS")),
        "upload_id": s.get("upload_id") or path.stem,
        "generation": s.get("generation"),
        "status": status,
        "last_error": s.get("last_error"),
        "pieces_total": total,
        "pieces_done": done,
        "pieces_sent": len(pending),
        "piece_size": psize,
        "blob_size": s.get("blob_size"),
        "bytes_done": min(done * psize, s.get("blob_size") or done * psize) if psize else None,
        "spent_sol": (s["spent_lamports"] / 1e9) if s.get("spent_lamports") is not None else None,
        "anchor": s.get("anchor"),
        "manifest_address": s.get("manifest_address"),
        "registry_address": s.get("registry_address"),
        "started_at": s.get("started_at"),
        "updated_at": s.get("updated_at") or path.stat().st_mtime,
        "bins": bins,
    }


@router.get("/ledger/status")
def ledger_status():
    return {"network": "devnet", "uploads": [u for u in (_summary(p) for p in uploads()) if u is not None]}
