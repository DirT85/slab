"""Multi-split checkpoint evaluation shared by the autonomy cycle.

Mirrors the trainer's eval exactly (fixed val seed, same batch/seq/autocast) so
candidate numbers are directly comparable to the accepted model's baseline. Each
split's loss is reported per-token AND per-character (bits/char), so the raw
cross-entropy differences between datasets don't get misread as skill change.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import torch

from packages.datasets.tokens import bits_per_char, chars_per_token, tokenize
from packages.model import checkpoint as ckpt
from packages.model.tokenizer_loader import tokenizer_from_checkpoint


def _get_batch(data: np.ndarray, batch: int, seq: int, gen: torch.Generator, device: str):
    seq = min(seq, len(data) - 2)  # short val splits (e.g. 32k-vocab tokens)
    ix = torch.randint(0, len(data) - seq - 1, (batch,), generator=gen)
    x = torch.stack([torch.from_numpy(data[i:i + seq].astype(np.int64)) for i in ix.tolist()])
    y = torch.stack([torch.from_numpy(data[i + 1:i + 1 + seq].astype(np.int64)) for i in ix.tolist()])
    return x.to(device, non_blocking=True), y.to(device, non_blocking=True)


@torch.no_grad()
def _loss(model, data, batch, seq, device, amp_dtype, iters=20, seed=0) -> float:
    model.eval()
    g = torch.Generator().manual_seed(seed)
    losses = []
    for _ in range(iters):
        if isinstance(data, tuple):
            from packages.datasets.chat_sft import get_batch_sft
            x, y = get_batch_sft(data, batch, seq, g, device)
        else:
            x, y = _get_batch(data, batch, seq, g, device)
        with torch.autocast(device_type="cuda", dtype=amp_dtype, enabled=device == "cuda"):
            _, loss = model(x, y)
        losses.append(loss.item())
    model.train()
    return float(np.mean(losses))


def evaluate_checkpoint(ckpt_dir, eval_specs, batch: int = 28, seq: int | None = None,
                        device: str | None = None, iters: int = 20, seed: int = 0) -> dict:
    """Return {dataset:split -> {val_loss, perplexity, bits_per_char, chars_per_token}} for a checkpoint."""
    if device is None:
        device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda":
        torch.backends.cuda.matmul.allow_tf32 = True
    model, meta, _ = ckpt.load(Path(ckpt_dir), device=device)
    if seq is None:
        seq = meta.get("config", {}).get("max_seq_len", 512)
    tok = tokenizer_from_checkpoint(Path(ckpt_dir))
    amp_dtype = torch.bfloat16 if device == "cuda" and torch.cuda.is_bf16_supported() else torch.float16

    out = {}
    for ds, split in eval_specs:
        from packages.datasets.chat_sft import CHAT_DATASETS, tokenize_sft
        data = tokenize_sft(ds, split, tok) if ds in CHAT_DATASETS else tokenize(ds, split, tok)
        loss = _loss(model, data, batch, seq, device, amp_dtype, iters=iters, seed=seed)
        key = f"{ds}:{split}"
        out[key] = {
            "val_loss": loss,
            "perplexity": math.exp(loss),
            "bits_per_char": bits_per_char(loss, ds, tok),
            "chars_per_token": chars_per_token(ds, tok),
            "loss_scope": "answer_only" if ds in CHAT_DATASETS else "all_tokens",
        }
    del model  # the autonomy daemon is long-lived: give the GPU back before the trainer subprocess runs
    if device == "cuda":
        torch.cuda.empty_cache()
    return {"step": meta.get("step"), "run": meta.get("run"), "evals": out}
