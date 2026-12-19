"""Read-only discovery and verification of published devnet Genesis records."""
from __future__ import annotations

import re
import time

from fastapi import APIRouter, HTTPException

from packages.genesis.fetch import fetch
from packages.genesis.registry import fetch_generation
from packages.genesis.rpc import RPC

router = APIRouter(prefix="/genesis", tags=["genesis"])

# Registry addresses are public pointers, not a server-side weight source.
REGISTRY_ADDRESSES = ("9j4Jq5HTpg81kyes2CRbpG81t1xkFEbdudztmA216U3q",
                      "C7NUsfYtPak2WztrEW1UYdctf5rUkniX7xtrHZBKuSM4")
ADDRESS = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
VERIFY_TTL_S = 300
_verify_cache: dict[str, tuple[float, dict]] = {}
_generations_cache: tuple[float, list[dict]] | None = None


def _rpc():
    return RPC()


def _explorer(address: str):
    return f"https://explorer.solana.com/address/{address}?cluster=devnet"


def _created(rpc, address):
    entries = rpc.call("getSignaturesForAddress", address, {"limit": 1000})
    if not entries:
        return None
    # The oldest signature is the account creation transaction.
    timestamp = entries[-1].get("blockTime")
    return timestamp


@router.get("/generations")
def generations():
    global _generations_cache
    if _generations_cache and time.monotonic() - _generations_cache[0] < VERIFY_TTL_S:
        return _generations_cache[1]
    try:
        rpc = _rpc()
        rows = []
        for address in REGISTRY_ADDRESSES:
            record = fetch_generation(rpc, address)
            rows.append({"id": record["generation"], "provider": record["storage_provider"],
                         "locator": record["locator"], "sha256": record["sha256"],
                         "parent": record["parent_generation"], "created": _created(rpc, address),
                         "registry_address": address, "registry_explorer": _explorer(address),
                         "params": record.get("params"), "eval": record.get("eval", {}),
                         "weights_bytes": record.get("weights_bytes"), "notes": record.get("notes", {})})
        _generations_cache = (time.monotonic(), rows)
        return rows
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        raise HTTPException(502, f"devnet registry unavailable: {exc}") from exc


@router.get("/verify/{manifest}")
def verify(manifest: str):
    if not ADDRESS.fullmatch(manifest):
        raise HTTPException(400, "invalid Solana address")
    cached = _verify_cache.get(manifest)
    if cached and time.monotonic() - cached[0] < VERIFY_TTL_S:
        return {**cached[1], "cached": True}
    try:
        rpc = _rpc()
        _, data = fetch(rpc, manifest)
        addresses = [item["address"] for item in data["chunks"]]
        registry_address = None
        for candidate in REGISTRY_ADDRESSES:
            record = fetch_generation(rpc, candidate)
            if record["locator"] == manifest and record["sha256"] == data["blob_sha256"]:
                registry_address = candidate
                break
        all_addresses = [*addresses, manifest] + ([registry_address] if registry_address else [])
        rent = sum(rpc.call("getAccountInfo", address, {"encoding": "base64"})["value"]["lamports"]
                   for address in all_addresses)
        result = {"verified": True, "generation": data["generation"],
                  "blob_sha256": data["blob_sha256"], "tokenizer_sha256": data["tokenizer_sha256"],
                  "bytes": data["blob_size"], "chunks": len(addresses),
                  "accounts": [{"address": address, "size": item["size"], "sha256": item["sha256"],
                                "explorer": _explorer(address)}
                               for address, item in zip(addresses, data["chunks"])],
                  "manifest_address": manifest, "manifest_explorer": _explorer(manifest),
                  "registry_address": registry_address,
                  "registry_explorer": _explorer(registry_address) if registry_address else None,
                  "rent_lamports": rent, "rent_sol": rent / 1_000_000_000,
                  "verified_at": int(time.time()), "cached": False}
        _verify_cache[manifest] = (time.monotonic(), result)
        return result
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        raise HTTPException(502, f"devnet verification failed: {exc}") from exc
