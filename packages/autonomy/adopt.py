"""Adopt a new base model (e.g. the FineWeb-Edu pretrain) as SLAB's accepted generation.

Different bases can use different tokenizers (4096 stories BPE vs 32k web BPE), so per-token
losses are not comparable. Adoption compares **bits per character** on held-out val sets only.

Rule: accept only if the candidate's bits/char is lower than the current accepted model's on EVERY
Solana set (a better average that hides a regression on one book is not enough). On acceptance the checkpoint is copied under checkpoints/accepted/, recorded in
the lifecycle state + generations registry, and objective convergence is reset so the autonomy
loop re-learns the Solana books on top of the new base. Never replaces the accepted model with a
worse one; refuses while a learning cycle holds the lock.
"""
from __future__ import annotations

import fcntl
import shutil
import time
from pathlib import Path

SOLANA_SETS = ["solana_docs", "anchor_docs", "program_examples"]
ALL_SETS = ["tinystories", *SOLANA_SETS]


def _bpc(evals: dict, sets: list[str]) -> float:
    vals = [evals[f"{s}:val"]["bits_per_char"] for s in sets if f"{s}:val" in evals]
    if len(vals) != len(sets):
        raise ValueError(f"missing evals for {sets}: have {sorted(evals)}")
    return sum(vals) / len(vals)


def adopt_base(ckpt_dir: Path, *, dry_run: bool = False, device: str | None = None, iters: int = 20,
               evaluate=None) -> dict:
    """Evaluate `ckpt_dir` against the accepted model; adopt it if better on Solana bits/char."""
    from apps.autonomy import ACCEPTED_DIR, _save_accepted
    from packages.autonomy.config import AUTONOMY_DIR
    from packages.autonomy.state import LifecycleState

    if evaluate is None:
        from packages.autonomy.evaluate import evaluate_checkpoint as evaluate
    ckpt_dir = Path(ckpt_dir).resolve()
    specs = [(s, "val") for s in ALL_SETS]

    AUTONOMY_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(AUTONOMY_DIR / "cycle.lock", "a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return {"adopted": False, "reason": "a learning cycle is running; try again after it finishes"}
    try:
        state = LifecycleState()
        accepted = state.get().get("accepted") or {}
        cand = evaluate(ckpt_dir, specs, device=device, iters=iters)["evals"]
        cand_bpc = _bpc(cand, SOLANA_SETS)
        base = None
        if accepted.get("path") and Path(accepted["path"]).exists():
            base = evaluate(Path(accepted["path"]), specs, device=device, iters=iters)["evals"]
        base_bpc = _bpc(base, SOLANA_SETS) if base else float("inf")
        result = {
            "candidate": str(ckpt_dir), "accepted_before": accepted.get("generation"),
            "candidate_bpc": {s: round(cand[f"{s}:val"]["bits_per_char"], 4) for s in ALL_SETS},
            "accepted_bpc": {s: round(base[f"{s}:val"]["bits_per_char"], 4) for s in ALL_SETS} if base else None,
            "solana_bpc": {"candidate": round(cand_bpc, 4), "accepted": round(base_bpc, 4) if base else None},
        }
        worse = [s for s in SOLANA_SETS
                 if base and cand[f"{s}:val"]["bits_per_char"] >= base[f"{s}:val"]["bits_per_char"]]
        if worse or cand_bpc >= base_bpc:
            return {**result, "adopted": False,
                    "reason": f"not better on Solana bits/char ({cand_bpc:.4f} vs {base_bpc:.4f}; "
                              f"not better on: {', '.join(worse) or 'mean'})"}
        if dry_run:
            return {**result, "adopted": False, "reason": "dry run: would adopt"}
        import json
        meta = json.loads((ckpt_dir / "meta.json").read_text())
        gen = meta.get("generation") or f"SLAB-B{int(time.time())}"
        dest = ACCEPTED_DIR / f"base_{ckpt_dir.parent.name}_{ckpt_dir.name}"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(ckpt_dir, dest)
        rec = {"generation": gen, "step": ckpt_dir.name, "path": str(dest), "promoted_at": time.time(),
               "objective": "base", "val_loss": None, "bits_per_char": cand_bpc, "evals": cand,
               "adopted_from": str(ckpt_dir), "replaced": accepted.get("generation")}
        _save_accepted(rec)
        fresh = LifecycleState()  # re-read: _save_accepted wrote through its own instance
        d = fresh.load()
        d["converged"] = {}
        d["recipe_rung"] = 0
        fresh.save()
        return {**result, "adopted": True, "generation": gen, "path": str(dest),
                "reason": f"better on Solana bits/char ({cand_bpc:.4f} < {base_bpc:.4f}); "
                          "objectives reset so the Solana books are re-learned on the new base"}
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()
