"""Safe checkpoints: weights in safetensors, optimizer/RNG state loaded with weights_only=True (no pickle exec)."""
from __future__ import annotations

import json
import time
from pathlib import Path

import torch
from safetensors.torch import load_model, save_model

from packages.common import sha256_file
from packages.model.slab_model import SlabConfig, SlabModel


def save(dir_: Path, model: SlabModel, optimizer=None, step: int = 0, extra: dict | None = None,
         rng: dict | None = None) -> Path:
    dir_ = Path(dir_)
    tmp = dir_.with_name(dir_.name + ".tmp")
    tmp.mkdir(parents=True, exist_ok=True)
    save_model(model, str(tmp / "model.safetensors"))
    state = {"step": step}
    if optimizer is not None:
        state["optimizer"] = optimizer.state_dict()
    if rng is not None:
        state["rng"] = rng
    torch.save(state, tmp / "state.pt")
    meta = {
        "step": step,
        "generation": getattr(model, "generation", "SLAB-G0000"),
        "config": json.loads(model.cfg.to_json()),
        "num_params": model.num_params(),
        "weights_sha256": sha256_file(tmp / "model.safetensors"),
        "saved_at": time.time(),
        **(extra or {}),
    }
    (tmp / "meta.json").write_text(json.dumps(meta, indent=2))
    if dir_.exists():
        import shutil
        shutil.rmtree(dir_)
    tmp.rename(dir_)  # atomic-ish: never leave a half-written checkpoint under the real name
    (dir_.parent / "latest.json").write_text(json.dumps({"path": dir_.name, "step": step}))
    return dir_


def _step_of(d: Path) -> int:
    try:
        return json.loads((d / "meta.json").read_text()).get("step", 0)
    except Exception:
        return 0


def _saved_at(d: Path) -> float:
    try:
        return json.loads((d / "meta.json").read_text()).get("saved_at", 0.0)
    except Exception:
        return 0.0


def latest(run_dir: Path) -> Path | None:
    """Highest-step checkpoint under run_dir (a run, or checkpoints/ root).

    Selects by step number, never mtime, so a stale mtime can't demote the
    most-advanced checkpoint; ties on step are broken by newest saved_at.
    Also self-heals a latest.json pointing at a deleted checkpoint."""
    run_dir = Path(run_dir)
    if (run_dir / "latest.json").exists():  # a run: step_* sits directly inside
        runs = [d for d in run_dir.glob("step_*") if (d / "model.safetensors").exists()]
    else:  # checkpoints/ root: one level of runs, then step_*
        runs = [d for d in run_dir.glob("*/step_*") if (d / "model.safetensors").exists()]
    return max(runs, key=lambda d: (_step_of(d), _saved_at(d))) if runs else None


def load(dir_: Path, device: str = "cpu", verify: bool = True):
    """Returns (model, meta, state). Raises if the weights hash does not match meta."""
    dir_ = Path(dir_)
    meta = json.loads((dir_ / "meta.json").read_text())
    if verify:
        actual = sha256_file(dir_ / "model.safetensors")
        if actual != meta["weights_sha256"]:
            raise ValueError(f"checkpoint integrity failure: {actual} != {meta['weights_sha256']}")
    model = SlabModel(SlabConfig.from_dict(meta["config"]))
    load_model(model, str(dir_ / "model.safetensors"), device="cpu")
    model.to(device)
    state = {}
    if (dir_ / "state.pt").exists():
        state = torch.load(dir_ / "state.pt", map_location="cpu", weights_only=True)
    return model, meta, state


def serving_checkpoint(ckpt_root: Path | None = None) -> Path | None:
    """The brain users talk to: the autonomy loop's accepted checkpoint (promoted or adopted),
    falling back to the highest-step checkpoint only when nothing has been accepted yet.
    Training runs (half-finished pretraining, candidates) are never served by accident."""
    try:
        from packages.autonomy.state import LifecycleState
        acc = (LifecycleState().get() or {}).get("accepted") or {}
        p = Path(acc["path"]) if acc.get("path") else None
        if p is not None and (p / "model.safetensors").exists():
            return p
    except Exception:
        pass
    if ckpt_root is None:
        from packages.common import CKPT_DIR as ckpt_root  # noqa: N811
    return latest(ckpt_root)
