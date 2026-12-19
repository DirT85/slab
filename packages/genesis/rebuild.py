"""Local-only rebuild job and read-only proof discovery for Solana devnet."""
from __future__ import annotations

import fcntl
import json
import os
import re
import time
from pathlib import Path

from packages import common


def ledger_dir() -> Path:
    return Path(os.environ.get("SLAB_RUN_DIR", common.RUN_DIR)) / "ledger"


def checkpoint_dir(generation: str) -> Path:
    if not isinstance(generation, str) or not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", generation):
        raise ValueError("Invalid ledger generation")
    return common.CKPT_DIR / "onchain" / generation


def uploads():
    return sorted((p for p in ledger_dir().glob("*.json") if not p.name.startswith("rebuild-")),
                  key=lambda p: p.stat().st_mtime_ns, reverse=True)


def latest_proof() -> dict:
    """Never fall back to an older success if a new rebuild failed."""
    try:
        path = max(ledger_dir().glob("rebuild-*.json"), key=lambda p: p.stat().st_mtime_ns, default=None)
        if path is None:
            return {"status": "pending"}
        proof = json.loads(path.read_text())
        if isinstance(proof, dict):
            return proof
    except (OSError, ValueError):
        pass
    return {"status": "error", "match": False}


class RebuildError(Exception):
    """Only fixed, public-safe error messages may be used here."""


def rebuild(upload_id: str | None = None) -> dict:
    """Explicit CLI invocation only. Never start a job from the API."""
    from packages.genesis import ledger

    path = next((p for p in uploads() if upload_id is None or p.stem == upload_id), None)
    if path is None:
        raise RebuildError("No matching upload found.")
    state = json.loads(path.read_text())
    if (state.get("status") != "done" or not state.get("manifest_address") or not state.get("registry_address")):
        raise RebuildError("The upload must finish before rebuilding.")
    uid = path.stem
    generation = state["generation"]
    out = checkpoint_dir(generation)
    expected = state["blob_sha256"]
    if state.get("upload_id") != uid or not re.fullmatch(r"[0-9a-f]{64}", expected) or state["piece_count"] <= 0:
        raise RebuildError("Invalid upload metadata.")
    proof = dict(upload_id=uid, generation=generation, status="running", rpc="helius (devnet)",
                 manifest_address=state["manifest_address"], registry_address=state["registry_address"],
                 started_at=time.time(), finished_at=None, seconds=0, pieces_read=0, pieces_total=state["piece_count"],
                 pieces_per_second=0, first_slot=None, last_slot=None, sha256_expected=expected,
                 sha256_got=None, match=False)
    del state  # release the full upload signature journal before loading the model
    destination = path.with_name(f"rebuild-{uid}.json")
    start = time.monotonic()

    def write():
        elapsed = time.monotonic() - start
        proof["seconds"] = round(elapsed, 3)
        proof["pieces_per_second"] = round(proof["pieces_read"] / max(elapsed, .001), 1)
        ledger._write(destination, proof)

    def progress(manifest, count, actual):
        if (manifest["upload_id"] != uid or manifest["generation"] != generation
                or manifest["piece_count"] != proof["pieces_total"] or manifest["blob_sha256"] != expected):
            raise RebuildError("The devnet manifest differs from the completed upload.")
        proof.update(pieces_read=count, sha256_got=actual, first_slot=manifest.get("first_slot"),
                     last_slot=manifest.get("last_slot"))
        write()

    # A second manual invocation should never spend credits concurrently or
    # overwrite the proof while another generation is being reconstructed.
    with (path.parent / ".rebuild.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RebuildError("A rebuild is already running.") from None
        write()
        try:
            ledger.fetch(proof["manifest_address"], rpc=ledger.rpc_for("helius"), out=out, progress=progress)
            if proof["sha256_got"] != expected or proof["pieces_read"] != proof["pieces_total"]:
                raise RebuildError("Rebuild verification failed.")
            proof.update(status="done", match=True)
        except (Exception, KeyboardInterrupt) as exc:
            # RPC exception text may include the private endpoint. Do not persist or echo it.
            message = str(exc) if isinstance(exc, RebuildError) else "Rebuild failed or was interrupted."
            proof.update(status="error", error=message)
            raise RebuildError(message) from None
        finally:
            proof["finished_at"] = time.time()
            write()
    return proof
