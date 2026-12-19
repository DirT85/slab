"""SLAB trainer: AMP, grad accumulation, clipping, cosine LR, seeded, resumable, NVML telemetry, SIGINT-safe.

Usage: python -m apps.trainer.train --run g0000 --preset g0000 --steps 2000 [--resume] [--profile eco|balanced|maximum]
"""
from __future__ import annotations

import argparse
import json
import math
import random
import signal
import time
from pathlib import Path

import numpy as np
import torch

from packages.autonomy.config import STOP_FILE
from packages.common import CKPT_DIR, DATA_DIR, RUN_DIR
from packages.model import checkpoint as ckpt
from packages.model.slab_model import PRESETS, SlabConfig, SlabModel
from packages.telemetry.events import EventStore
from packages.telemetry.gpu import gpu_stats

PROFILES = {
    # micro_batch, grad_accum, max_temp_c (pause above), vram_fraction cap
    # balanced targets ~9.5 GiB of the 12 GiB when the GPU is otherwise idle;
    # micro_batch/grad_accum are a starting point and auto-halve on OOM.
    "eco": {"micro_batch": 2, "grad_accum": 8, "max_temp_c": 72, "vram_fraction": 0.10, "sleep_s": 0.02},
    "balanced": {"micro_batch": 28, "grad_accum": 1, "max_temp_c": 80, "vram_fraction": 0.80, "sleep_s": 0.0},
    "maximum": {"micro_batch": 16, "grad_accum": 1, "max_temp_c": 83, "vram_fraction": 0.92, "sleep_s": 0.0},
    "chat_sft": {"micro_batch": 1, "grad_accum": 8, "max_temp_c": 80, "vram_fraction": 0.80, "sleep_s": 0.0},
    # rented H100: same 8-example step size as chat_sft, done in one pass instead of 8
    "chat_sft_h100": {"micro_batch": 8, "grad_accum": 1, "max_temp_c": 90, "vram_fraction": 0.90, "sleep_s": 0.0},
}
KWH_PRICE = 0.10


def tokenize_split(split: str, tok, dataset: str = "tinystories") -> np.ndarray:
    """Tokenize a dataset split once and cache as uint16 .npy (vocab < 65536)."""
    from packages.datasets.tokens import tokenize
    return tokenize(dataset, split, tok)


def bits_per_char(loss_per_token: float, dataset: str, tok=None) -> float:
    """Convert natural-log loss/token to bits/char (single source of truth)."""
    from packages.datasets.tokens import bits_per_char as _bpc
    return _bpc(loss_per_token, dataset, tok)


@torch.no_grad()
def eval_splits(train_data, eval_specs, model, prof, seq, device, amp_dtype, tok=None):
    """Evaluate every eval split (dataset:split) against this candidate, plus bits/char."""
    from packages.datasets.tokens import chars_per_token
    if tok is None:
        from packages.tokenizer.bpe import SlabTokenizer
        tok = SlabTokenizer()
    out = {}
    for ds, split in eval_specs:
        from packages.datasets.chat_sft import CHAT_DATASETS, tokenize_sft
        data = tokenize_sft(ds, split, tok) if ds in CHAT_DATASETS else tokenize_split(split, tok, ds)
        loss = evaluate(model, data, prof["micro_batch"], seq, device, amp_dtype)
        key = f"{ds}:{split}"
        out[key] = {"val_loss": loss, "perplexity": math.exp(loss),
                    "bits_per_char": bits_per_char(loss, ds, tok),
                    "chars_per_token": chars_per_token(ds, tok),
                    "loss_scope": "answer_only" if ds in CHAT_DATASETS else "all_tokens"}
    return out


def get_batch(data: np.ndarray, batch: int, seq: int, gen: torch.Generator, device: str):
    seq = min(seq, len(data) - 2)  # short val splits (e.g. 32k-vocab tokens)
    ix = torch.randint(0, len(data) - seq - 1, (batch,), generator=gen)
    x = torch.stack([torch.from_numpy(data[i:i + seq].astype(np.int64)) for i in ix.tolist()])
    y = torch.stack([torch.from_numpy(data[i + 1:i + 1 + seq].astype(np.int64)) for i in ix.tolist()])
    return x.to(device, non_blocking=True), y.to(device, non_blocking=True)


def _mix_get_batch(train_data: dict, weights: dict, batch: int, seq: int, gen: torch.Generator, device: str):
    """Sample one micro-batch from the dataset mix, weighted by the objective's mix policy."""
    import random as _r
    names = list(train_data)
    w = [weights.get(n, 1.0) for n in names]
    pick = _r.choices(names, weights=w, k=1)[0]
    from packages.datasets.chat_sft import get_batch_sft
    data = train_data[pick]
    return pick, *(get_batch_sft(data, batch, seq, gen, device) if isinstance(data, tuple)
                   else get_batch(data, batch, seq, gen, device))


def _ckpt_val_loss(d) -> float:
    try:
        return json.loads((d / "meta.json").read_text()).get("val_loss", float("inf"))
    except Exception:
        return float("inf")


@torch.no_grad()
def evaluate(model, data, batch, seq, device, amp_dtype, iters=20, seed=0) -> float:
    model.eval()
    g = torch.Generator().manual_seed(seed)  # fixed val batches -> comparable across steps
    losses = []
    for _ in range(iters):
        if isinstance(data, tuple):
            from packages.datasets.chat_sft import get_batch_sft
            x, y = get_batch_sft(data, batch, seq, g, device)
        else:
            x, y = get_batch(data, batch, seq, g, device)
        with torch.autocast(device_type="cuda", dtype=amp_dtype, enabled=device == "cuda"):
            _, loss = model(x, y)
        losses.append(loss.item())
    model.train()
    return float(np.mean(losses))


def lr_at(step, total, base, warmup, min_ratio=0.1):
    if step < warmup:
        return base * (step + 1) / warmup
    p = min(1.0, (step - warmup) / max(1, total - warmup))
    return base * (min_ratio + (1 - min_ratio) * 0.5 * (1 + math.cos(math.pi * p)))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="g0000")
    ap.add_argument("--preset", default="g0000", choices=list(PRESETS))
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--seq", type=int, default=None)
    ap.add_argument("--lr", type=float, default=None)
    ap.add_argument("--warmup", type=int, default=None)
    ap.add_argument("--profile", default="balanced", choices=list(PROFILES))
    ap.add_argument("--eval-every", type=int, default=None)
    ap.add_argument("--ckpt-every", type=int, default=None)
    ap.add_argument("--log-every", type=int, default=10)
    ap.add_argument("--seed", type=int, default=1337)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--cpu", action="store_true")
    ap.add_argument("--ckpt-dir", default=str(CKPT_DIR))
    ap.add_argument("--config", default=None, help="JSON config file with 'model' (SlabConfig) and optional 'train' overrides")
    ap.add_argument("--objective", default=None, help="autonomy objective id (controls train dataset + eval splits)")
    ap.add_argument("--resume-from", default=None, help="checkpoint dir to seed weights from (fresh run, keeps its own step counter)")
    ap.add_argument("--eval-splits", default=None, help="comma list dataset:split to eval each eval_every (default from objective)")
    ap.add_argument("--mix", default=None, help='JSON {dataset: weight} overriding the objective mix, e.g. for a fresh lesson')
    ap.add_argument("--replay-share", type=float, default=None,
                    help="weight for forgetting/replay datasets in the train mix (overrides objective default)")
    args = ap.parse_args(argv)

    cfg_overrides: dict = {}
    if args.config:
        with open(args.config) as f:
            cjson = json.load(f)
        cfg_overrides = cjson.get("model", {})
        # config supplies defaults; explicit CLI flags win
        for k in ("steps", "seq", "lr", "warmup", "eval_every", "ckpt_every"):
            if getattr(args, k) is None and k in cjson.get("train", {}):
                setattr(args, k, cjson["train"][k])
    # fall back to built-in defaults when neither config nor CLI set them
    args.steps = args.steps if args.steps is not None else 2000
    args.seq = args.seq if args.seq is not None else 256
    args.lr = args.lr if args.lr is not None else 1e-3
    args.warmup = args.warmup if args.warmup is not None else 100
    args.eval_every = args.eval_every if args.eval_every is not None else 100
    args.ckpt_every = args.ckpt_every if args.ckpt_every is not None else 250

    prof = PROFILES[args.profile]
    device = "cuda" if torch.cuda.is_available() and not args.cpu else "cpu"
    amp_dtype = torch.bfloat16 if device == "cuda" and torch.cuda.is_bf16_supported() else torch.float16
    run_dir = Path(args.ckpt_dir) / args.run
    run_dir.mkdir(parents=True, exist_ok=True)
    ev = EventStore()
    job = f"train:{args.run}"

    random.seed(args.seed); np.random.seed(args.seed); torch.manual_seed(args.seed)
    if device == "cuda":
        torch.cuda.set_per_process_memory_fraction(prof["vram_fraction"])
        torch.backends.cuda.matmul.allow_tf32 = True

    from packages.tokenizer.bpe import SlabTokenizer
    from packages.model.tokenizer_loader import tokenizer_from_checkpoint
    from packages.autonomy.objectives import get_objective, resolve_train_datasets, resolve_eval_splits, mix_weights
    _tok_src = ckpt.latest(run_dir) if args.resume else (Path(args.resume_from) if args.resume_from else None)
    tok = tokenizer_from_checkpoint(_tok_src) if _tok_src else SlabTokenizer()

    objective = get_objective(args.objective) if args.objective else None
    train_datasets = resolve_train_datasets(objective)
    eval_specs = resolve_eval_splits(args.eval_splits, objective)
    from packages.datasets.chat_sft import CHAT_DATASETS, tokenize_sft
    train_data = {ds: (tokenize_sft(ds, "train", tok) if objective and objective.id == "chat" and ds in CHAT_DATASETS
                       else tokenize_split("train", tok, ds)) for ds in train_datasets}
    mix_w = {ds: w for ds, w in zip(train_datasets, mix_weights(objective, train_datasets))}
    if args.mix:
        override = json.loads(args.mix)
        mix_w = {ds: float(override.get(ds, w)) for ds, w in mix_w.items()}
    if args.replay_share is not None:
        # override the objective's default replay weight on the forgetting datasets
        for ds in train_datasets:
            if objective and ds in objective.forgetting:
                mix_w[ds] = args.replay_share * (0.1 if objective.id == "chat" else 1.0)
    if objective and objective.id == "chat":
        chat_tokens = sum(len(train_data[ds][0]) for ds in CHAT_DATASETS if ds in train_data)
        effective_tokens = prof["micro_batch"] * prof["grad_accum"] * args.seq
        max_sft_steps = max(1, 2 * chat_tokens // effective_tokens)
        if args.steps > max_sft_steps:
            raise ValueError(f"chat SFT exceeds two epochs: {args.steps} steps > {max_sft_steps}")
    ev.emit("DATASET", "train mix", {"mix": mix_w, "objective": objective.id if objective else None}, job=job)

    start_step = 0
    resume_from = ckpt.latest(run_dir) if args.resume else None
    seed_from = Path(args.resume_from) if args.resume_from else None
    if resume_from:
        model, meta, state = ckpt.load(resume_from, device=device)
        start_step = state.get("step", meta["step"])
    elif seed_from:
        # Continue a model's weights as a fresh candidate; optimizer/RNG/step reset.
        model, meta, _ = ckpt.load(seed_from, device=device)
        state = {}
    else:
        base = {**PRESETS[args.preset].__dict__, "vocab_size": tok.vocab_size, "max_seq_len": max(args.seq, 512)}
        base.update(cfg_overrides)
        cfg = SlabConfig(**base)
        model = SlabModel(cfg).to(device)
        state = {}
    model.train()
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, betas=(0.9, 0.95), weight_decay=0.1,
                            fused=device == "cuda")
    if state.get("optimizer"):
        opt.load_state_dict(state["optimizer"])
    gen = torch.Generator().manual_seed(args.seed + start_step)
    if state.get("rng") and "batch_gen" in state["rng"]:
        gen.set_state(state["rng"]["batch_gen"])
    scaler = torch.amp.GradScaler("cuda", enabled=device == "cuda" and amp_dtype == torch.float16)

    n_params = model.num_params()
    ev.emit("TRAIN", f"{'Resumed' if resume_from else 'Started'} run {args.run} at step {start_step} on {device}",
            {"run": args.run, "step": start_step, "num_params": n_params, "device": device,
             "profile": args.profile, "config": json.loads(model.cfg.to_json()),
             "train_tokens": {ds: int(len(d[0]) if isinstance(d, tuple) else len(d)) for ds, d in train_data.items()},
             "objective": objective.id if objective else None,
             "seed_from": str(seed_from) if seed_from else None,
             "resumed_from": str(resume_from) if resume_from else None, "total_steps": args.steps},
            generation="SLAB-G0000", job=job)

    stop = {"flag": False}
    def _sig(signum, _frame):
        stop["flag"] = True
    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    stop_file = RUN_DIR / f"{args.run}.stop"  # API drops this file to request a stop

    # cumulative stats survive resume
    hist_path = run_dir / "history.jsonl"
    totals = {"tokens": 0, "energy_wh": 0.0, "train_seconds": 0.0}
    if resume_from and state.get("rng", {}).get("totals"):
        totals.update(json.loads(state["rng"]["totals"]))

    def save_ckpt(step, val_loss=None):
        rng = {"batch_gen": gen.get_state(), "totals": json.dumps(totals)}
        d = ckpt.save(run_dir / f"step_{step:06d}", model, opt, step,
                      extra={"run": args.run, "val_loss": val_loss, "tokenizer_sha256": tok.sha256, "tokenizer_path": str(tok.path),
                             "tokenizer_file": tok.path.name, "tokens_seen": totals["tokens"]}, rng=rng)
        import shutil as _sh
        if not (d / tok.path.name).exists():
            _sh.copy2(tok.path, d / tok.path.name)  # checkpoint is self-contained (tokenizer_from_checkpoint)
        # disk is tight (home ~99% full): keep last 2 + best-by-val-loss
        steps = sorted(run_dir.glob("step_*"))
        keep = {s for s in steps[-2:]}
        best_prev = None
        if val_loss is not None:
            prev = [s for s in steps if s != d and (s / "meta.json").exists()]
            best_prev = min(prev, key=_ckpt_val_loss, default=None)
        if best_prev is not None and _ckpt_val_loss(best_prev) < val_loss:
            keep.add(best_prev)  # earlier checkpoint still the best -> protect it
        for old in steps:
            if old not in keep:
                import shutil; shutil.rmtree(old, ignore_errors=True)
        ev.emit("TRAIN", f"Checkpoint saved at step {step}", {"path": str(d), "step": step, "val_loss": val_loss},
                generation="SLAB-G0000", job=job)

    if start_step == 0:
        v0 = eval_splits(train_data, eval_specs, model, prof, args.seq, device, amp_dtype, tok)
        ev.emit("EVAL", f"Initial eval (candidate) {json.dumps(v0)}", {"step": 0, "evals": v0},
                generation="SLAB-G0000", job=job)
        with open(hist_path, "a") as f:
            f.write(json.dumps({"step": 0, "evals": v0}) + "\n")

    step = start_step
    last_val = None
    last_evals = {}
    t_last = time.time()
    tokens_window = 0
    while step < args.steps and not stop["flag"]:
        if stop_file.exists():
            stop_file.unlink()
            stop["flag"] = True
        # pause --stop drops this run-agnostic file: halt at the next step boundary;
        # the final save_ckpt below still persists a checkpoint before exit.
        if STOP_FILE.exists():
            STOP_FILE.unlink()
            stop["flag"] = True
        g = gpu_stats() if device == "cuda" else {}
        if g.get("temp_c") and g["temp_c"] >= prof["max_temp_c"]:
            ev.emit("GPU", f"GPU at {g['temp_c']}°C ≥ {prof['max_temp_c']}°C — cooling down 10s", g, severity="warning", job=job)
            time.sleep(10)
            continue
        t0 = time.time()
        lr = lr_at(step, args.steps, args.lr, args.warmup)
        for pg in opt.param_groups:
            pg["lr"] = lr
        loss_acc = 0.0
        try:
            for _ in range(prof["grad_accum"]):
                _, x, y = _mix_get_batch(train_data, mix_w, prof["micro_batch"], args.seq, gen, device)
                with torch.autocast(device_type="cuda", dtype=amp_dtype, enabled=device == "cuda"):
                    _, loss = model(x, y)
                scaler.scale(loss / prof["grad_accum"]).backward()
                loss_acc += loss.item() / prof["grad_accum"]
        except (torch.OutOfMemoryError, RuntimeError) as e:
            # cuBLASLt handle creation under a tight cap also raises CUDA OOM as plain RuntimeError
            if "out of memory" not in str(e).lower() and "CUBLAS_STATUS_ALLOC_FAILED" not in str(e):
                raise
            opt.zero_grad(set_to_none=True)
            torch.cuda.empty_cache()
            if prof["micro_batch"] <= 1:
                raise  # nothing left to halve (it used to double grad_accum forever)
            prof = {**prof, "micro_batch": prof["micro_batch"] // 2, "grad_accum": prof["grad_accum"] * 2}
            ev.emit("WARNING", f"VRAM pressure — halving micro batch to {prof['micro_batch']}", prof, severity="warning", job=job)
            continue
        # unscaled clipping: inf/nan grads clip to zero; no scaler.unscale_ (breaks resume of the scale state)
        gnorm = torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0, error_if_nonfinite=False).item()
        scaler.step(opt); scaler.update()
        opt.zero_grad(set_to_none=True)
        if device == "cuda":
            torch.cuda.synchronize()
        step += 1
        dt = time.time() - t0
        ntok = prof["micro_batch"] * prof["grad_accum"] * args.seq
        totals["tokens"] += ntok
        totals["train_seconds"] += dt
        tokens_window += ntok
        if g.get("power_w"):
            totals["energy_wh"] += g["power_w"] * dt / 3600.0
        if prof["sleep_s"]:
            time.sleep(prof["sleep_s"])

        if step % args.eval_every == 0 or step == args.steps:
            evals = eval_splits(train_data, eval_specs, model, prof, args.seq, device, amp_dtype, tok)
            last_evals = evals
            last_val = evals.get(objective.eval + ":val", {}).get("val_loss") if objective else \
                       (evals.get("tinystories:val", {}).get("val_loss"))
            ev.emit("EVAL", f"Step {step}: {json.dumps(evals)}", {"step": step, "evals": evals},
                    generation="SLAB-G0000", job=job)
        if step % args.log_every == 0 or step == args.steps:
            el = time.time() - t_last
            tps = tokens_window / el if el > 0 else 0.0
            tokens_window, t_last = 0, time.time()
            rec = {"step": step, "total_steps": args.steps, "loss": loss_acc, "lr": lr, "grad_norm": gnorm,
                   "tokens_per_s": tps, "step_ms": dt * 1000, "tokens": totals["tokens"],
                   "energy_wh": totals["energy_wh"], "energy_cost_usd": totals["energy_wh"] / 1000 * KWH_PRICE,
                   "vram_alloc_mb": torch.cuda.max_memory_allocated() / 2**20 if device == "cuda" else None,
                   "gpu": g, "val_loss": last_val}
            ev.emit("TRAIN", f"step {step}/{args.steps} loss {loss_acc:.4f} {tps:,.0f} tok/s", rec,
                    generation="SLAB-G0000", job=job)
            with open(hist_path, "a") as f:
                f.write(json.dumps({k: v for k, v in rec.items() if k != "gpu"}) + "\n")
        if step % args.ckpt_every == 0:
            save_ckpt(step, last_val)

    save_ckpt(step, last_val)
    reason = "interrupted (graceful)" if stop["flag"] else "completed"
    ev.emit("TRAIN", f"Run {args.run} {reason} at step {step}",
            {"step": step, "reason": reason, "totals": totals, "evals": last_evals},
            generation="SLAB-G0000", job=job)
    print(json.dumps({"step": step, "reason": reason, "evals": last_evals, **totals}))


if __name__ == "__main__":
    main()
