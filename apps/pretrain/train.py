"""SLAB web pretraining on one rented GPU (RunPod), time-budgeted.

Trains a fresh SLAB model (same original architecture as packages/model) on FineWeb-Edu tokens
from packages/datasets/fineweb_edu.py. Designed so a fixed dollar budget is never exceeded:
  - `--hours` is a hard wall-clock budget for training; after a short warm-up the script
    measures real throughput and sizes the cosine schedule to finish inside it;
  - checkpoints every `--ckpt-minutes` and on SIGTERM/SIGINT, resumable with `--resume`;
  - writes history.jsonl (loss, val loss, tokens/s, MFU) and a final checkpoint whose meta.json
    names the tokenizer and dataset manifest, so the desktop can import and serve it.

Usage (pod):   python -m apps.pretrain.train --data /workspace/fineweb --out /workspace/run --hours 7
Usage (trial): python -m apps.pretrain.train --data D --out O --preset tiny --max-steps 30
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import signal
import time
from pathlib import Path

import numpy as np
import torch

from packages.model import checkpoint as ckpt
from packages.model.slab_model import SlabConfig, SlabModel

PRESETS = {
    # ~235M params with a 32k vocab: fits ~5B tokens in ~7 h on one H100 (Chinchilla-ish 20 tok/param)
    "web-235m": dict(vocab_size=32768, dim=1024, n_layers=16, n_heads=16, max_seq_len=1024),
    # ~435M: the "bigger brain" (head dim 64); ~135k tok/s on one H100 -> ~4.4B tokens in 9 h
    "web-400m": dict(vocab_size=32768, dim=1280, n_layers=20, n_heads=20, max_seq_len=1024),
    # ~125M: for a cheaper/shorter budget
    "web-125m": dict(vocab_size=32768, dim=768, n_layers=12, n_heads=12, max_seq_len=1024),
    # desktop smoke test only
    "tiny": dict(vocab_size=32768, dim=256, n_layers=4, n_heads=4, max_seq_len=256),
}
GPU_PEAK_BF16 = {"H100": 989e12, "A100": 312e12, "L40S": 362e12, "4090": 165e12, "3060": 51e12}


def peak_flops() -> float | None:
    if not torch.cuda.is_available():
        return None
    name = torch.cuda.get_device_name(0)
    for k, v in GPU_PEAK_BF16.items():
        if k in name:
            return v
    return None


class Batches:
    """Random contiguous windows from a uint16 memmap (no full load into RAM)."""

    def __init__(self, path: Path, seq: int, seed: int):
        self.data = np.memmap(path, dtype=np.uint16, mode="r")
        self.seq = seq
        self.rng = np.random.default_rng(seed)

    def get(self, batch: int, device: str):
        ix = self.rng.integers(0, len(self.data) - self.seq - 1, size=batch)
        buf = np.stack([self.data[i:i + self.seq + 1] for i in ix]).astype(np.int64)
        t = torch.from_numpy(buf)
        if device == "cuda":
            t = t.pin_memory().to(device, non_blocking=True)
        return t[:, :-1], t[:, 1:]


@torch.no_grad()
def evaluate(model, val: Batches, batch: int, iters: int, device: str) -> float:
    model.eval()
    rng = val.rng
    val.rng = np.random.default_rng(0)  # same windows every time -> comparable curve
    losses = []
    for _ in range(iters):
        x, y = val.get(batch, device)
        with torch.autocast("cuda", dtype=torch.bfloat16, enabled=device == "cuda"):
            _, loss = model(x, y)
        losses.append(loss.item())
    val.rng = rng
    model.train()
    return float(np.mean(losses))


def lr_at(step: int, total: int, base: float, warmup: int, min_ratio: float = 0.1) -> float:
    if step < warmup:
        return base * (step + 1) / warmup
    p = min(1.0, (step - warmup) / max(1, total - warmup))
    return base * (min_ratio + (1 - min_ratio) * 0.5 * (1 + math.cos(math.pi * p)))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True, help="dir with train.bin, val.bin, manifest.json, tokenizer")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--preset", default="web-235m", choices=list(PRESETS))
    ap.add_argument("--hours", type=float, default=7.0, help="hard training wall-clock budget")
    ap.add_argument("--max-steps", type=int, default=None, help="cap steps (trials)")
    ap.add_argument("--tokens-per-step", type=int, default=262_144)
    ap.add_argument("--micro-batch", type=int, default=32)
    ap.add_argument("--lr", type=float, default=6e-4)
    ap.add_argument("--warmup", type=int, default=300, help="LR warm-up steps")
    ap.add_argument("--eval-every", type=int, default=250)
    ap.add_argument("--eval-iters", type=int, default=40)
    ap.add_argument("--ckpt-minutes", type=float, default=30)
    ap.add_argument("--compile", action="store_true", help="torch.compile the model (faster on H100)")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--extend", action="store_true",
                    help="with --resume: keep weights/optimizer but start a fresh LR schedule sized to --hours")
    ap.add_argument("--seed", type=int, default=1337)
    a = ap.parse_args(argv)

    torch.manual_seed(a.seed)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True
    manifest = json.loads((a.data / "manifest.json").read_text())
    tok_file = a.data / manifest["tokenizer"]["path"]
    cfg = SlabConfig(**PRESETS[a.preset], arch_id="slab-dec-v1")
    if cfg.vocab_size != manifest["tokenizer"]["vocab_size"]:
        raise SystemExit(f"preset vocab {cfg.vocab_size} != tokenizer vocab {manifest['tokenizer']['vocab_size']}")
    seq = cfg.max_seq_len
    micro = a.micro_batch
    accum = max(1, a.tokens_per_step // (micro * seq))
    tokens_per_step = micro * seq * accum

    model = SlabModel(cfg)
    model.generation = f"SLAB-W{a.preset.split('-')[-1].upper()}"
    model.to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=a.lr, betas=(0.9, 0.95), weight_decay=0.1,
                            fused=device == "cuda")
    a.out.mkdir(parents=True, exist_ok=True)
    hist_path = a.out / "history.jsonl"
    step, total_steps, train_seconds = 0, None, 0.0
    if a.resume and (latest := ckpt.latest(a.out)) is not None:
        m2, meta, state = ckpt.load(latest, device=device)
        model.load_state_dict(m2.state_dict())
        opt.load_state_dict(state["optimizer"])
        step = meta["step"]
        total_steps = meta.get("total_steps")
        train_seconds = meta.get("train_seconds", 0.0)
        print(f"resumed {latest.name} at step {step}/{total_steps}")
    start, ts0 = 0, 0.0
    if a.extend:  # continue reading: new warm-up + cosine over this session's budget only
        start, ts0, total_steps = step, train_seconds, None
    fwd = torch.compile(model) if a.compile else model
    train = Batches(a.data / "train.bin", seq, a.seed + step)
    val = Batches(a.data / "val.bin", seq, 0)
    n_params = model.num_params()
    flops_per_token = 6 * n_params + 12 * cfg.n_layers * cfg.dim * seq  # weights + attention
    peak = peak_flops()
    budget_s = a.hours * 3600
    print(f"{a.preset}: {n_params / 1e6:.1f}M params, {tokens_per_step} tokens/step "
          f"(micro {micro} x accum {accum} x seq {seq}), budget {a.hours} h, train tokens "
          f"{manifest['splits']['train']['tokens'] / 1e9:.2f}B")

    stop = {"flag": False}
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.__setitem__("flag", True))

    def save(tag: str):
        extra = {"total_steps": total_steps, "train_seconds": train_seconds, "preset": a.preset,
                 "tokens_seen": step * tokens_per_step, "tokenizer_file": tok_file.name,
                 "tokenizer_sha256": manifest["tokenizer"]["sha256"],
                 "dataset": {k: manifest[k] for k in ("name", "revision", "license", "attribution")},
                 "save_reason": tag}
        d = ckpt.save(a.out / f"step_{step:06d}", model, opt, step=step, extra=extra)
        shutil.copy2(tok_file, d / tok_file.name)
        for old in sorted(a.out.glob("step_*"))[:-2]:  # keep the newest two
            shutil.rmtree(old, ignore_errors=True)
        print(f"checkpoint {d.name} ({tag})")

    calib_steps = 20
    t_last_ckpt = time.time()
    t_calib = None
    model.train()
    while True:
        if total_steps is not None and step >= total_steps:
            break
        if a.max_steps is not None and step >= a.max_steps:
            break
        if stop["flag"] or train_seconds - ts0 >= budget_s:
            break
        t0 = time.time()
        lr = lr_at(step - start, (total_steps or 10**9) - start, a.lr, a.warmup)
        for g in opt.param_groups:
            g["lr"] = lr
        loss_sum = 0.0
        for _ in range(accum):
            x, y = train.get(micro, device)
            with torch.autocast("cuda", dtype=torch.bfloat16, enabled=device == "cuda"):
                _, loss = fwd(x, y)
            (loss / accum).backward()
            loss_sum += loss.item() / accum
        gn = torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0).item()
        opt.step()
        opt.zero_grad(set_to_none=True)
        if device == "cuda":
            torch.cuda.synchronize()
        dt = time.time() - t0
        step += 1
        train_seconds += dt
        tps = tokens_per_step / dt
        # size the schedule from measured throughput (skip compile warm-up steps)
        if total_steps is None and step == start + 5:
            t_calib = (time.time(), train_seconds)
        if total_steps is None and t_calib and step == start + 5 + calib_steps:
            sec_per_step = (train_seconds - t_calib[1]) / calib_steps
            total_steps = int((budget_s - (train_seconds - ts0)) / sec_per_step) + step
            if a.max_steps:
                total_steps = min(total_steps, a.max_steps)
            print(f"measured {sec_per_step:.3f} s/step -> schedule {total_steps} steps "
                  f"({total_steps * tokens_per_step / 1e9:.2f}B tokens)")
        row = {"step": step, "total_steps": total_steps, "loss": round(loss_sum, 4), "lr": lr,
               "grad_norm": round(gn, 3), "tokens_per_s": round(tps), "train_seconds": round(train_seconds, 1),
               "tokens_seen": step * tokens_per_step}
        if peak:
            row["mfu"] = round(flops_per_token * tps / peak, 3)
        if step % a.eval_every == 0 or step == 1:
            row["val_loss"] = round(evaluate(model, val, micro, a.eval_iters, device), 4)
        if step % 10 == 0 or "val_loss" in row:
            with open(hist_path, "a") as f:
                f.write(json.dumps(row) + "\n")
            print(json.dumps(row))
        if time.time() - t_last_ckpt > a.ckpt_minutes * 60:
            save("periodic")
            t_last_ckpt = time.time()

    final_val = evaluate(model, val, micro, a.eval_iters * 2, device)
    with open(hist_path, "a") as f:
        f.write(json.dumps({"step": step, "final_val_loss": final_val}) + "\n")
    save("final" if not stop["flag"] else "stopped")
    print(json.dumps({"done": True, "step": step, "final_val_loss": final_val,
                      "train_hours": round(train_seconds / 3600, 2),
                      "tokens_seen": step * tokens_per_step}))


if __name__ == "__main__":
    main()
