"""Isolated inference over the last verified ledger rebuild. Never invokes a fetch."""
from __future__ import annotations

import json
import threading

from fastapi import HTTPException

from packages.genesis.rebuild import checkpoint_dir, latest_proof
from packages.inference.generate import SlabGenerator
from packages.inference.tidy import trim_repeats
from packages.telemetry import chatlog

LABEL = "from the brain rebuilt off Solana"
NOT_READY = "The rebuilt brain isn't ready yet. Please try again after verification."
_lock = threading.Lock()
_generator = None
_loaded = None


def _brain():
    global _generator, _loaded
    proof = latest_proof()
    actual = proof.get("sha256_got")
    if (proof.get("status") != "done" or proof.get("match") is not True
            or not actual or actual != proof.get("sha256_expected")):
        raise HTTPException(503, NOT_READY)
    path = checkpoint_dir(proof["generation"])
    key = (path, proof["manifest_address"], actual, proof["finished_at"])
    if not (path / "model.safetensors").is_file() or (path / "latest.json").exists():
        raise HTTPException(503, NOT_READY)
    if _loaded != key:
        meta = json.loads((path / "meta.json").read_text())
        if (meta.get("generation") != proof["generation"] or meta.get("ledger_manifest") != proof["manifest_address"]
                or meta.get("ledger_blob_sha256") != actual):
            raise HTTPException(503, NOT_READY)
        # Forbid the normal generator's legacy fallback to a local training tokenizer.
        if meta.get("tokenizer_kind") != "utf8-bytes-v1" and (
                meta.get("tokenizer_file") != "tokenizer.json" or not meta.get("tokenizer_sha256")):
            raise HTTPException(503, NOT_READY)
        _loaded = _generator = None
        _generator = SlabGenerator(path, device="auto-cpu")
        _loaded = key
    return _generator


def answer(body):
    question = body.message.strip()
    if not question:
        raise HTTPException(422, "message cannot be blank")
    # Sync FastAPI endpoint runs in the worker pool. Serialize loading and sampling
    # to avoid allocating a second copy on a concurrent first request.
    with _lock:
        try:
            gen = _brain()
        except (OSError, KeyError, ValueError, TypeError, RuntimeError):
            raise HTTPException(503, NOT_READY) from None
        result = gen.sample(f"User: {question}\nSLAB:", max_new_tokens=min(body.max_new_tokens, 80),
                            temperature=body.temperature, stop="\nUser:")
    text = trim_repeats(result.text.split("\nUser:", 1)[0])
    chatlog.record("onchain", body.session, question, text, LABEL)
    return {"kind": "model", "text": text, "label": LABEL}
