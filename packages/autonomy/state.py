"""Autonomy lifecycle state: durable JSON journal of every cycle, candidate and promotion.

The orchestrator updates this in place; the API reads it to render the Nervous
System panel. All writes are atomic (tmp + rename) so a crash mid-cycle can never
leave a half-written state file.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from packages.autonomy.config import PAUSE_FILE, STATE_PATH, STOP_FILE


def _empty() -> dict:
    return {
        "schema": 1,
        "updated_at": 0.0,
        "enabled": True,
        "paused": False,
        "pause_reason": None,
        "accepted": None,          # {"generation", "step", "path", "promoted_at", "val_loss", ...}
        "current": None,           # active cycle descriptor
        "in_progress": None,       # partial cycle (cycle_id, candidate_dir, recipe, recipe_rung, started_at)
        "cycles": [],              # newest first
        "last_report_at": 0.0,
        "recipe_rung": 0,          # current recipe-ladder index (0 = aggressive start)
        "converged": {},          # objective id -> {"converged_at", "generation", "metrics", "reason"}
        "metrics": {               # running counters
            "cycles_completed": 0,
            "candidates_trained": 0,
            "candidates_promoted": 0,
            "candidates_rejected": 0,
            "retries_used": 0,
        },
    }


class LifecycleState:
    def __init__(self, path: Path = STATE_PATH):
        self.path = path
        self._data = None

    def load(self) -> dict:
        if self._data is not None:
            return self._data
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text())
                if d.get("schema") == 1:
                    self._data = d
                    return d
            except Exception:
                pass
        self._data = _empty()
        return self._data

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        d = self.load()
        d["updated_at"] = time.time()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=2))
        tmp.replace(self.path)
        return self.path

    def get(self) -> dict:
        return self.load()

    def set(self, **kw) -> dict:
        d = self.load()
        for k, v in kw.items():
            d[k] = v
        self.save()
        return d

    def touch_metric(self, key: str, delta: int = 1) -> dict:
        d = self.load()
        d["metrics"][key] = d["metrics"].get(key, 0) + delta
        self.save()
        return d

    def append_cycle(self, cycle: dict, keep: int = 100) -> dict:
        d = self.load()
        d["cycles"] = [cycle] + d["cycles"][: keep - 1]
        self.save()
        return d

    def replace_current(self, cycle: dict) -> dict:
        """Update the in-flight cycle in place (cycles[0] is the current one while running)."""
        d = self.load()
        if d["cycles"]:
            d["cycles"][0] = cycle
        else:
            d["cycles"] = [cycle]
        d["current"] = cycle.get("cycle_id")
        self.save()
        return d

    def set_accepted(self, rec: dict) -> dict:
        d = self.load()
        d["accepted"] = rec
        self.save()
        return d

    def recipe_rung(self) -> int:
        return self.load().get("recipe_rung", 0)

    def set_recipe_rung(self, idx: int) -> dict:
        d = self.load()
        d["recipe_rung"] = max(0, idx)
        self.save()
        return d

    def converged_objectives(self) -> set[str]:
        return set(self.load().get("converged", {}).keys())

    def mark_converged(self, obj_id: str, rec: dict) -> dict:
        d = self.load()
        d.setdefault("converged", {})[obj_id] = rec
        # start the next objective at the aggressive rung
        d["recipe_rung"] = 0
        self.save()
        return d


def pause(reason: str = "owner emergency stop", stop: bool = False) -> dict:
    """Pause autonomy: write the durable flag file and mirror it into state.

    stop=True additionally signals a running candidate to halt at its next
    checkpoint save (the trainer polls STOP_FILE).
    """
    RUN_DIR_ = PAUSE_FILE.parent
    RUN_DIR_.mkdir(parents=True, exist_ok=True)
    PAUSE_FILE.write_text(reason + "\n")
    if stop:
        STOP_FILE.parent.mkdir(parents=True, exist_ok=True)
        STOP_FILE.write_text("")
    st = LifecycleState()
    return st.set(paused=True, pause_reason=reason)


def resume() -> dict:
    """Clear the pause flag (and any pending stop), resuming new cycles."""
    PAUSE_FILE.unlink(missing_ok=True)
    STOP_FILE.unlink(missing_ok=True)
    st = LifecycleState()
    return st.set(paused=False, pause_reason=None)


def is_paused() -> bool:
    """Authoritative check: the durable flag file, not a possibly-stale state blob."""
    return PAUSE_FILE.exists()