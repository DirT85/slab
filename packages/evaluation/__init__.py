"""Model evaluation: held-out loss and perplexity from a checkpoint, reusable and CLI-runnable.

Used for M1's "evaluation infrastructure": post-hoc, reproducible scoring of any
checkpoint against the same fixed val batches the trainer uses, so numbers are
comparable across steps and runs.

Run:  .venv/bin/python -m packages.evaluation [checkpoint_dir] [--iters 20]
"""
from __future__ import annotations

import argparse
import json
import math

import numpy as np
import torch

from packages.common import DATA_DIR
from packages.model.checkpoint import latest, load
from packages.model.tokenizer_loader import tokenizer_from_checkpoint
from packages.tokenizer.bpe import SlabTokenizer


def _val_data(tok: SlabTokenizer) -> np.ndarray:
    """Load the cached val tokens for this tokenizer (same cache key as the trainer)."""
    from packages.datasets.tinystories import iter_texts

    cache = DATA_DIR / "tokens" / f"tinystories_val_{tok.sha256[:12]}.npy"
    if cache.exists():
        return np.load(cache)
    cache.parent.mkdir(parents=True, exist_ok=True)
    ids: list[int] = []
    for enc in tok.tok.encode_batch(list(iter_texts("val"))):
        ids.append(1)  # BOS
        ids.extend(enc.ids)
        ids.append(2)  # EOS
    arr = np.asarray(ids, dtype=np.uint16)
    np.save(cache, arr)
    return arr


def _get_batch(data: np.ndarray, batch: int, seq: int, gen: torch.Generator, device: str):
    seq = min(seq, len(data) - 2)  # short val splits (e.g. 32k-vocab tokens)
    ix = torch.randint(0, len(data) - seq - 1, (batch,), generator=gen)
    x = torch.stack([torch.from_numpy(data[i:i + seq].astype(np.int64)) for i in ix.tolist()])
    y = torch.stack([torch.from_numpy(data[i + 1:i + 1 + seq].astype(np.int64)) for i in ix.tolist()])
    return x.to(device, non_blocking=True), y.to(device, non_blocking=True)


@torch.no_grad()
def evaluate(model, data, batch, seq, device, iters=20, seed=0, amp_dtype=None) -> dict:
    """Mean val loss + perplexity over iters fixed-seed batches (comparable across runs)."""
    was_training = model.training
    model.eval()
    g = torch.Generator().manual_seed(seed)
    losses = []
    for _ in range(iters):
        x, y = _get_batch(data, batch, seq, g, device)
        if amp_dtype is not None and device == "cuda":
            with torch.autocast(device_type="cuda", dtype=amp_dtype):
                _, loss = model(x, y)
        else:
            _, loss = model(x, y)
        losses.append(loss.item())
    model.train(was_training)
    mean = float(np.mean(losses))
    return {"val_loss": mean, "perplexity": math.exp(mean), "iters": iters}


def evaluate_checkpoint(ckpt_dir, device=None, iters=20, batch=28, seq=None, seed=0) -> dict:
    """Load a checkpoint (or the latest under a run dir) and score it on the val set.

    Defaults match the trainer's own eval loop (balanced micro_batch=28, seq from
    the checkpoint's max_seq_len, seed=0, iters=20), so the reported val_loss is
    directly comparable to the trainer's recorded val_loss for the same step."""
    import pathlib

    run = pathlib.Path(ckpt_dir)
    if not (run / "meta.json").exists():  # a run dir -> resolve to latest checkpoint
        run = latest(run)
    if run is None:
        raise FileNotFoundError(f"no checkpoint under {ckpt_dir}")
    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    if device == "cuda":
        torch.backends.cuda.matmul.allow_tf32 = True  # match the trainer's matmul precision
    model, meta, _ = load(run, device=device)
    if seq is None:
        seq = meta.get("config", {}).get("max_seq_len", 256)
    tok = tokenizer_from_checkpoint(run)
    data = _val_data(tok)
    amp_dtype = torch.bfloat16 if device == "cuda" and torch.cuda.is_bf16_supported() else torch.float16
    res = evaluate(model, data, batch, seq, device, iters=iters, seed=seed, amp_dtype=amp_dtype)
    res.update({"step": meta.get("step"), "run": meta.get("run"), "num_params": model.num_params(),
                "batch": batch, "seq": seq})
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m packages.evaluation")
    ap.add_argument("ckpt", nargs="?", default="checkpoints/g0000",
                    help="checkpoint dir or run dir (defaults to latest under it)")
    ap.add_argument("--iters", type=int, default=20)
    ap.add_argument("--batch", type=int, default=28, help="match trainer balanced micro_batch")
    ap.add_argument("--seq", type=int, default=None, help="default: checkpoint max_seq_len")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--device", default=None)
    a = ap.parse_args(argv)
    print(json.dumps(evaluate_checkpoint(a.ckpt, device=a.device, iters=a.iters,
                                         batch=a.batch, seq=a.seq, seed=a.seed), indent=2))


if __name__ == "__main__":
    main()