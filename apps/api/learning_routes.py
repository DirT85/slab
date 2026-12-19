"""GET /learning — one read-only snapshot of SLAB's autonomous learning for the Learning page.

Combines the lifecycle state (accepted generation, recent cycles and decisions), live progress of
the newest candidate run (from its history.jsonl), recent notable events, and the GPU.
"""
from __future__ import annotations

import json
import time

from fastapi import APIRouter

from packages.common import CKPT_DIR

router = APIRouter()

NOISY = ("VRAM pressure",)


def _evals(e: dict | None) -> dict:
    return {k: round(v["val_loss"], 3) for k, v in (e or {}).items() if v.get("val_loss") is not None}


def _live_run() -> dict | None:
    """Newest candidate run's progress, from its history.jsonl."""
    # autonomy candidates and hand-run chat lessons (checkpoints/sft_trial/<run>/)
    hists = sorted([*CKPT_DIR.glob("cand_*/*/history.jsonl"), *CKPT_DIR.glob("lessons/*/*/history.jsonl"),
                    *CKPT_DIR.glob("sft_trial/*/history.jsonl")],
                   key=lambda p: p.stat().st_mtime)
    if not hists:
        return None
    h = hists[-1]
    rows = []
    for line in h.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    train = [r for r in rows if r.get("loss") is not None]
    vals = [{"step": r["step"], "val_loss": round(r["val_loss"], 3)} for r in rows if r.get("val_loss") is not None]
    last = train[-1] if train else {}
    age = time.time() - h.stat().st_mtime
    return {
        "run": f"{h.parent.parent.name}/{h.parent.name}",
        "active": age < 120 and last.get("step", 0) < last.get("total_steps", 0),
        "updated_s_ago": round(age),
        "step": last.get("step"), "total_steps": last.get("total_steps"),
        "loss": round(last["loss"], 3) if "loss" in last else None,
        "tokens_per_s": round(last.get("tokens_per_s") or 0),
        "loss_curve": [{"step": r["step"], "loss": round(r["loss"], 3)} for r in train][-200:],
        "val_curve": vals,
        "start_evals": _evals(rows[0].get("evals")) if rows and rows[0].get("evals") else {},
    }


def _pretrain_runs() -> list[dict]:
    """Every large web-pretraining run (apps/pretrain), newest first, from checkpoints/web*/history.jsonl.
    A run on a rented pod is mirrored into checkpoints/web*-pod/ by `scripts/pod sync`."""
    hists = sorted(CKPT_DIR.glob("web*/history.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [r for r in (_pretrain_run(h) for h in hists) if r]


def _pretrain() -> dict | None:
    """The active pretraining run if any, else the newest one."""
    runs = _pretrain_runs()
    return next((r for r in runs if r["active"]), runs[0] if runs else None)


def _pretrain_run(h) -> dict | None:
    rows = []
    for line in h.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    train = [r for r in rows if r.get("loss") is not None]
    if not train:
        return None
    last = train[-1]
    age = time.time() - h.stat().st_mtime
    done = any("final_val_loss" in r for r in rows)
    secs_per_step = last["train_seconds"] / max(1, last["step"])
    left = (last.get("total_steps") or last["step"]) - last["step"]
    return {
        "run": h.parent.name, "where": "Rented GPU" if h.parent.name.endswith("-pod") else "Your GPU",
        "active": age < 300 and not done, "done": done,
        "step": last["step"], "total_steps": last.get("total_steps"),
        "loss": last["loss"], "tokens_per_s": last.get("tokens_per_s"),
        "tokens_seen": last.get("tokens_seen"), "updated_s_ago": round(age),
        "eta_hours": round(left * secs_per_step / 3600, 1),
        "loss_curve": [{"step": r["step"], "loss": r["loss"]} for r in train][::max(1, len(train) // 200)],
        "val_curve": [{"step": r["step"], "val_loss": r["val_loss"]} for r in rows if r.get("val_loss") is not None],
    }


def _events(limit: int = 15) -> list[dict]:
    from packages.telemetry.events import EventStore
    out = []
    for r in reversed(EventStore().latest(limit=400)):  # latest() is oldest-first
        if r["category"] == "WARNING" and any(n in r["message"] for n in NOISY):
            continue
        out.append({"ts": r["ts"], "category": r["category"], "severity": r["severity"], "message": r["message"]})
        if len(out) >= limit:
            break
    return out


def _lines(path: Path) -> int:
    try:
        with path.open("rb") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


def _writer(log: Path, unit: str) -> dict:
    """Last progress line of a practice writer's log, plus whether it is running."""
    import re
    import subprocess
    active = subprocess.run(["systemctl", "--user", "is-active", "--quiet", unit]).returncode == 0
    last = ""
    try:
        last = [l for l in log.read_text(errors="ignore").splitlines() if "chats/h" in l or "passages/h" in l][-1]
    except (OSError, IndexError):
        pass
    num = lambda pat: (lambda m: float(m.group(1)) if m else None)(re.search(pat, last))
    return {"running": active, "kept": num(r"'kept': (\d+)"), "per_hour": num(r"([\d.]+) (?:chats|passages)/h"),
            "paid_usd": num(r"paid \$([\d.]+)")}


def _material() -> dict:
    """What SLAB has to study, and who is writing more right now (helper models)."""
    from packages.common import DATA_DIR
    proc = DATA_DIR / "processed"
    run = CKPT_DIR.parent / "run"
    casual_raw = sum(len(json.loads(l).get("pairs", [])) for p in (proc / "chat_casual" / "raw.jsonl",
                     proc / "chat_casual" / "raw-cloud.jsonl") if p.exists()
                     for l in p.read_text(errors="ignore").splitlines() if l.strip())
    return {
        "piles": [
            {"name": "Wikipedia & docs Q&A", "study": _lines(proc / "chat_docs_qa" / "train.jsonl")},
            {"name": "Slang & casual chats", "study": _lines(proc / "chat_casual" / "train.jsonl"), "written": casual_raw},
            {"name": "About SLAB", "study": _lines(proc / "chat_slab" / "train.jsonl")},
            {"name": "Math", "study": _lines(proc / "chat_math" / "train.jsonl")},
        ],
        "writers": [
            {"name": "Free cloud models (NVIDIA Nemotron ×3) + DeepSeek Flash, via OpenRouter",
             **_writer(run / "casual-cloud.log", "slab-casual-cloud")},
            {"name": "Qwen 9B on the home GPU", **_writer(run / "casual-maker.log", "slab-casual-maker")},
        ],
        "review": _lines(proc / "chat_casual" / "review.jsonl"),
    }


def _status(s: dict) -> str:
    """One plain sentence: what the learning loop is doing right now."""
    import subprocess
    if subprocess.run(["systemctl", "--user", "is-active", "--quiet", "slab-autonomy"]).returncode != 0:
        why = CKPT_DIR.parent / "run" / "autonomy" / "off_reason.txt"
        return why.read_text().strip() if why.exists() else "Lessons are switched off right now."
    live = _live_run()
    if live and live["active"]:
        return f"Lesson running: step {live['step']} of {live['total_steps']}."
    if s.get("in_progress"):
        return "Starting the next lesson (loading data)."
    last = next((c for c in s.get("cycles", []) if c.get("decision")), None)
    rung = s.get("recipe_rung") or 0
    if last and last.get("decision") != "promote" and rung == 0:
        return ("Last 3 lessons all made the brain worse, so they were thrown away. "
                "It has likely learned what this study material can teach; it needs new material to improve.")
    nxt = s.get("next_run_at")
    if nxt:
        return "Between lessons. Next one starts at " + time.strftime("%-I:%M %p", time.localtime(nxt)) + "."
    return "Waiting for the next lesson."


@router.get("/learning")
async def learning():
    from packages.autonomy.state import LifecycleState
    from packages.telemetry.gpu import gpu_stats
    s = LifecycleState().get()
    acc = s.get("accepted") or {}
    cycles = []
    for c in s.get("cycles", [])[:20]:  # stored newest-first
        cycles.append({
            "id": c.get("cycle_id"), "objective": c.get("objective"),
            "decision": c.get("decision"), "reason": c.get("reason"),
            "evals": _evals(c.get("evals")), "baseline": _evals(c.get("baseline")),
            "recipe": c.get("recipe"), "rung": c.get("recipe_rung"),
            "completed_at": c.get("completed_at"),
        })
    return {
        "enabled": s.get("enabled"), "paused": s.get("paused"), "pause_reason": s.get("pause_reason"),
        "next_run_at": s.get("next_run_at"),
        "status": _status(s),
        "accepted": {"generation": acc.get("generation"), "objective": acc.get("objective"),
                     "evals": _evals(acc.get("evals")), "promoted_at": acc.get("promoted_at")},
        "current_cycle": s.get("current"),
        "metrics": s.get("metrics"),
        "cycles": cycles,
        "live": _live_run(),
        "pretrain": _pretrain(),
        "pretrain_runs": _pretrain_runs(),
        "events": _events(),
        "material": _material(),
        "gpu": gpu_stats(),
        "now": time.time(),
    }
