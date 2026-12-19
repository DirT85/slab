"""Autonomy configuration: cycle policy, resource limits, promotion thresholds.

Everything lives in one plain dict so it is trivially serialisable into the
lifecycle state for dashboard display. Defaults target the M2 real run: BALANCED
GPU profile, one short candidate cycle on the Solana-docs objective, safe
promotion only.
"""
from __future__ import annotations

from pathlib import Path

from packages.common import CKPT_DIR, RUN_DIR

AUTONOMY_DIR = RUN_DIR / "autonomy"
STATE_PATH = AUTONOMY_DIR / "state.json"
ACCEPTED_LINK = CKPT_DIR / "accepted"          # stable "current best" record
PRESERVE_DIR = CKPT_DIR / "preserve"           # copies of accepted generations
REPORT_PATH = AUTONOMY_DIR / "report.md"
PAUSE_FILE = RUN_DIR / "autonomy.pause"        # present = paused: no new cycles start
STOP_FILE = RUN_DIR / "autonomy.stop"          # present = running candidate stops at next checkpoint

DEFAULTS: dict = {
    "enabled": True,
    # One complete cycle every N minutes (wall clock between cycle starts).
    # 30 min while iterating; the ladder-exhausted fallback below is longer.
    "cycle_interval_minutes": 30,
    # When the recipe ladder is exhausted, back off to this longer interval.
    "exhausted_interval_minutes": 720,
    # First unconverged objective to pursue (order matters).
    "objective_priority": ["solana-docs", "solana-dev", "chat"],
    # Minimum idle time on the graphical session before GPU work is allowed.
    "idle_minutes_required": 2,
    # Pause GPU work when any GPU exceeds this temperature (Celsius).
    "max_temp_c": 80,
    "min_free_vram_mb": 2048,
    # Defer when another process keeps the GPU compute-busy above this %.
    "max_gpu_util_pct": 30,
    # Pause GPU work when system 1m load average exceeds this (cores-normalised).
    "max_load_1m": 8.0,
    # Bounded retries for the whole cycle and for the train subprocess.
    "max_cycle_retries": 3,
    "max_train_retries": 2,
    "retry_backoff_seconds": 60,
    # After a skipped/deferred cycle (locked, busy, hot) the daemon re-checks
    # this soon rather than waiting a full interval.
    "deferred_retry_seconds": 120,
    # Trainer settings for a candidate (overrides passed on the CLI).
    "train": {
        "profile": "balanced",
        "preset": "g0001",
        "steps": 120,
        "eval_every": 20,
        "ckpt_every": 50,
        "micro_batch": 28,       # used by the independent eval pass
        "seq": 512,
        "timeout_seconds": 3600,
    },
    # Recipe ladder: after each forgetting rejection, advance one rung (more
    # replay, lower LR, fewer steps) to hold prior skills. Index 0 is the
    # aggressive starting recipe; the last rung is the most conservative.
    "recipe_ladder": [
        {"replay_share": 0.25, "lr": 6e-4, "steps": 800},
        {"replay_share": 0.5,  "lr": 3e-4, "steps": 400},
        {"replay_share": 1.0,  "lr": 1.5e-4, "steps": 200},
    ],
    # A reject at the top rung means we've tried the most conservative recipe
    # and it still doesn't improve -> the objective has converged. Mark it done,
    # reset the ladder to rung 0, and move to the next unconverged objective.
    "converge_on_top_rung_reject": True,
    # Promotion thresholds (objective = Solana docs; forgetting = TinyStories).
    "promotion": {
        "min_improvement": 0.005,        # objective val loss must drop by >= this
        "max_forgetting_regression": 0.02,  # forgetting val loss may rise by <= this
    },
    # Evaluation pass.
    "eval": {
        "iters": 20,
        "batch": 28,
        "seed": 0,
    },
    # Daily report + dashboard heartbeat.
    "report": {
        "daily_at_hour": 8,
    },
}


def load_config() -> dict:
    """Load the merged config (defaults overlaid with run/autonomy/config.json if present).

    SLAB_AUTONOMY_CONFIG can point at an alternate JSON file (used by tests).
    """
    import copy
    import json
    import os
    cfg = copy.deepcopy(DEFAULTS)
    user_path = Path(os.environ.get("SLAB_AUTONOMY_CONFIG", AUTONOMY_DIR / "config.json"))
    if user_path.exists():
        try:
            _merge(cfg, json.loads(user_path.read_text()))
        except Exception:
            pass
    return cfg


def _merge(dst: dict, src: dict) -> None:
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = v


def save_config(cfg: dict) -> Path:
    import json
    AUTONOMY_DIR.mkdir(parents=True, exist_ok=True)
    (AUTONOMY_DIR / "config.json").write_text(json.dumps(cfg, indent=2))
    return AUTONOMY_DIR / "config.json"


def recipe_rung(cfg: dict, idx: int) -> dict:
    """Return the recipe at rung idx, clamped to the ladder bounds."""
    ladder = cfg.get("recipe_ladder") or []
    if not ladder:
        return {}
    idx = max(0, min(idx, len(ladder) - 1))
    return dict(ladder[idx])


def ladder_len(cfg: dict) -> int:
    return len(cfg.get("recipe_ladder") or [])


def ladder_exhausted(cfg: dict, idx: int) -> bool:
    return idx >= ladder_len(cfg)
