"""SLAB autonomous learning cycle — deterministic orchestration (Nervous System).

The full cycle, looped unattended:

  OBSERVE  -> read GPU/load/temperature/idle, decide whether it is safe to train
  pick objective -> first not-yet-converged objective (M2: solana-docs)
  prepare/validate data -> confirm token arrays exist; verify tokenizer coverage
  train candidate -> subprocess from the current accepted checkpoint
  evaluate -> objective val + forgetting split (TinyStories) val, bits/char
  promote/reject -> promote only if objective improves AND forgetting does not
                    regress past the configured bound; never replace accepted
                    with a worse model
  preserve -> accepted.json + generations registry; schedule next

Survives reboot: state + schedule live on disk, systemd --user restarts the
daemon which resumes from checkpoints/state. Resource guards (hot GPU, busy
desktop) throttle or pause; retries are bounded; a daily report goes to the
event log and a JSON report file.
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from packages.autonomy.config import AUTONOMY_DIR, DEFAULTS, load_config, recipe_rung, ladder_exhausted, ladder_len
from packages.autonomy.evaluate import evaluate_checkpoint
from packages.autonomy.objectives import get_objective, next_unconverged_objective, resolve_eval_splits, resolve_train_datasets
from packages.autonomy.state import LifecycleState, is_paused
from packages.common import CKPT_DIR, ROOT
from packages.telemetry.events import EventStore
from packages.telemetry.gpu import gpu_stats

ACCEPTED_DIR = CKPT_DIR / "accepted"
MIN_FREE_GB = 8
GENERATIONS_FILE = AUTONOMY_DIR / "generations.json"
CYCLE_LOCK_PATH = AUTONOMY_DIR / "cycle.lock"


def _acquire_cycle_lock(ev: EventStore) -> tuple[bool, object | None]:
    """Take an OS flock for the whole cycle. Kernel releases it on any exit (incl. SIGKILL)."""
    CYCLE_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    fh = open(CYCLE_LOCK_PATH, "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        _emit(ev, "CYCLE", "cycle locked by another instance; skipping", severity="info")
        return False, None
    return True, fh


def _emit(ev: EventStore, category: str, message: str, payload: dict | None = None, severity="info"):
    ev.emit(category, message, payload or {}, severity=severity)


def observe(ev: EventStore, cfg: dict) -> dict:
    """Return a resource report and a go/no-go decision with a reason."""
    g = gpu_stats() if torch_cuda_available() else {}
    load = 0.0
    try:
        load = float(open("/proc/loadavg").read().split()[0])
    except Exception:
        pass
    idle = idle_minutes()
    report = {"gpu": g, "load_1m": load, "idle_minutes": idle, "ts": time.time()}
    if cfg["max_load_1m"] and load > cfg["max_load_1m"]:
        report["go"] = False
        report["reason"] = f"system busy (load {load:.2f} > {cfg['max_load_1m']})"
        return report
    if cfg["idle_minutes_required"] and idle is not None and idle < cfg["idle_minutes_required"]:
        report["go"] = False
        report["reason"] = f"desktop active (idle {idle:.0f}m < {cfg['idle_minutes_required']}m)"
        return report
    if g.get("temp_c") and cfg["max_temp_c"] and g["temp_c"] >= cfg["max_temp_c"]:
        report["go"] = False
        report["reason"] = f"GPU hot ({g['temp_c']}C >= {cfg['max_temp_c']}C)"
        return report
    # another process owns most of the VRAM (e.g. LM Studio) -> defer instead of OOM-crashing
    free_mb = g.get("vram_free_mb")
    if free_mb is not None and free_mb < cfg.get("min_free_vram_mb", 2048):
        report["go"] = False
        report["reason"] = f"GPU busy (only {free_mb:.0f}MiB VRAM free < {cfg['min_free_vram_mb']}MiB)"
        return report
    # defer when another process keeps the GPU compute-busy (e.g. llama-server inference)
    if g.get("util_pct") is not None and g["util_pct"] > cfg.get("max_gpu_util_pct", 30):
        report["go"] = False
        report["reason"] = f"GPU busy ({g['util_pct']:.0f}% util > {cfg.get('max_gpu_util_pct', 30)}%)"
        return report
    report["go"] = True
    report["reason"] = "ok"
    return report


def torch_cuda_available() -> bool:
    try:
        import torch
        return torch.cuda.is_available()
    except Exception:
        return False


def idle_minutes() -> float | None:
    """Best-effort user idle estimate: loginctl IdleSinceHint (usec since boot) vs /proc/uptime.

    Returns None when the hint is unavailable (e.g. Hyprland never sets
    IdleSinceHint), so the caller can skip the idle gate instead of falsely
    reporting "desktop active".
    """
    try:
        uptime_s = float(open("/proc/uptime").read().split()[0])
    except Exception:
        return None
    try:
        out = subprocess.run(["loginctl", "list-sessions", "--no-legend"], capture_output=True, text=True, timeout=5)
        best: float | None = None
        for line in out.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                sid = parts[0]
                r = subprocess.run(["loginctl", "show-session", sid, "-p", "IdleSinceHint"],
                                   capture_output=True, text=True, timeout=5)
                val = r.stdout.strip().split("=", 1)[-1]
                try:
                    since = float(val)
                except ValueError:
                    continue
                if since:
                    idle_s = uptime_s - since / 1_000_000
                    if idle_s > 0:
                        best = idle_s / 60.0 if best is None else max(best, idle_s / 60.0)
        return best
    except Exception:
        return None


def _accepted_record() -> dict | None:
    """The currently accepted model, from lifecycle state (single source of truth)."""
    return LifecycleState().get().get("accepted")


def _bootstrap_accepted(ev: EventStore) -> dict | None:
    """First run: adopt the latest M1 checkpoint as the accepted model."""
    from packages.model.checkpoint import latest
    m1 = latest(CKPT_DIR / "m1")
    if m1 is None:
        _emit(ev, "CYCLE", "no accepted model and no M1 checkpoint to bootstrap from", severity="error")
        return None
    rec = {"generation": "SLAB-G0000", "step": m1.name, "path": str(m1),
           "promoted_at": 0.0, "objective": "bootstrap", "val_loss": None, "evals": {}}
    _save_accepted(rec)
    _emit(ev, "CYCLE", f"bootstrapped accepted model from {m1}", {"path": str(m1)})
    return rec


def _save_accepted(rec: dict):
    """Persist the accepted model to lifecycle state and append to the generations registry."""
    LifecycleState().set_accepted(rec)
    AUTONOMY_DIR.mkdir(parents=True, exist_ok=True)
    d = {"history": []}
    if GENERATIONS_FILE.exists():
        try:
            d = json.loads(GENERATIONS_FILE.read_text())
        except Exception:
            d = {"history": []}
    d["accepted"] = rec
    d.setdefault("history", []).append(rec)
    tmp = GENERATIONS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2))
    tmp.replace(GENERATIONS_FILE)


def _run_trainer(cfg, objective, accepted, candidate_dir: Path, recipe: dict, ev: EventStore, resume: bool = False) -> dict:
    """Launch the trainer subprocess for one candidate, returning its parsed result.

    candidate_dir is the run directory itself: the trainer writes step_NNNNNN
    checkpoints directly under it. recipe supplies steps/lr/replay_share.
    resume=True reloads the candidate's own latest checkpoint (optimizer/RNG/step)
    instead of seeding fresh from the accepted model.
    """
    steps = recipe.get("steps", cfg["train"]["steps"])
    chat_sft = objective.id == "chat"
    cmd = [
        sys.executable, "-m", "apps.trainer.train",
        "--run", candidate_dir.name,
        "--ckpt-dir", str(candidate_dir.parent),
        "--objective", objective.id,
        "--steps", str(steps),
        "--profile", "chat_sft" if chat_sft else cfg["train"]["profile"],
        "--preset", cfg["train"]["preset"],
        "--eval-every", str(cfg["train"]["eval_every"]),
        "--ckpt-every", str(cfg["train"]["ckpt_every"]),
    ]
    if chat_sft:
        cmd += ["--seq", "512", "--warmup", "20"]
    if resume:
        cmd += ["--resume"]
    else:
        cmd += ["--resume-from", str(accepted["path"])]
    if recipe.get("lr") is not None:
        cmd += ["--lr", str(recipe["lr"])]
    if recipe.get("replay_share") is not None:
        cmd += ["--replay-share", str(recipe["replay_share"])]
    _emit(ev, "CYCLE", f"training candidate {candidate_dir.name} objective={objective.id} "
                       f"recipe={json.dumps(recipe)}", {"cmd": " ".join(cmd[2:]), "recipe": recipe})
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=cfg["train"]["timeout_seconds"])
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-2000:]
        _emit(ev, "CYCLE", f"trainer failed rc={proc.returncode}", {"stderr_tail": tail}, severity="error")
        return {"ok": False, "rc": proc.returncode, "stderr_tail": tail}
    # parse the last JSON line of stdout
    out = {}
    for line in (proc.stdout or "").strip().splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                out = json.loads(line)
            except Exception:
                pass
    out["ok"] = True
    return out


def _eval_objective(objective, candidate_ckpt: Path, cfg: dict) -> dict:
    specs = resolve_eval_splits(None, objective)
    return evaluate_checkpoint(candidate_ckpt, specs, batch=1 if objective.id == "chat" else cfg["train"]["micro_batch"],
                               seq=512 if objective.id == "chat" else cfg["train"]["seq"],
                               device="cuda" if torch_cuda_available() else "cpu",
                               iters=cfg["eval"]["iters"], seed=cfg["eval"]["seed"])


def _promote_decision(objective, baseline: dict, candidate_evals: dict, cfg: dict) -> tuple[bool, str, dict]:
    """Promote only if objective improves AND no forgetting split regresses past its bound."""
    if objective.id == "chat":
        return _chat_decision(baseline, candidate_evals, cfg)
    obj_key = f"{objective.eval}:val"
    obj_base = baseline.get(obj_key, {}).get("val_loss", float("inf"))
    obj_cand = candidate_evals.get(obj_key, {}).get("val_loss", float("inf"))
    notes = {"obj_baseline": obj_base, "obj_candidate": obj_cand}

    improvement = obj_cand < obj_base - cfg["promotion"]["min_improvement"]
    notes["improvement"] = improvement

    if not improvement:
        return False, f"objective {obj_key} did not improve ({obj_cand:.4f} vs {obj_base:.4f})", notes

    for forget in objective.forgetting:
        fkey = f"{forget}:val"
        f_base = baseline.get(fkey, {}).get("val_loss", float("inf"))
        f_cand = candidate_evals.get(fkey, {}).get("val_loss", float("inf"))
        regress = f_cand - f_base
        notes[f"forgetting_{forget}_delta"] = regress
        if regress > cfg["promotion"]["max_forgetting_regression"]:
            return False, (f"forgetting split {fkey} regressed {regress:.4f} "
                           f"(limit {cfg['promotion']['max_forgetting_regression']})"), notes

    return True, "promoted", notes


CHAT_NEW = ("chat_docs_qa", "chat_casual", "chat_slab")  # material the brain hasn't memorised: must improve
CHAT_OLD = ("chat_oasst", "chat_dolly", "chat_oasst1")    # already memorised: may only slip a little
CHAT_OLD_MAX_SLIP = 0.06


def _chat_decision(baseline: dict, cand: dict, cfg: dict) -> tuple[bool, str, dict]:
    def loss(d, k):
        return d.get(f"{k}:val", {}).get("val_loss")
    notes, gains = {}, []
    for k in CHAT_NEW:
        b, c = loss(baseline, k), loss(cand, k)
        if b is not None and c is not None:
            gains.append(b - c)
            notes[f"{k}_delta"] = c - b
    if not gains or sum(gains) / len(gains) < cfg["promotion"]["min_improvement"]:
        return False, f"new material did not improve (avg gain {sum(gains) / max(1, len(gains)):.4f})", notes
    for k in CHAT_OLD + tuple(f for f in ("tinystories", "solana_docs")):
        b, c = loss(baseline, k), loss(cand, k)
        if b is None or c is None:
            continue
        notes[f"{k}_delta"] = c - b
        limit = CHAT_OLD_MAX_SLIP if k in CHAT_OLD else cfg["promotion"]["max_forgetting_regression"]
        if c - b > limit:
            return False, f"{k} got worse by {c - b:.4f} (limit {limit})", notes
    return True, "promoted", notes


def _report_card_gate(accepted: Path, candidate: Path) -> tuple[bool, str, dict]:
    """Chat lessons must also not make SLAB's real answers worse (50 everyday questions)."""
    from packages.evaluation.report_card import run as card_run
    out_dir = ROOT / "run" / "report_card"
    out_dir.mkdir(parents=True, exist_ok=True)
    device = "cuda" if torch_cuda_available() else "cpu"
    # always re-score the live brain: lookup/fact changes move the card, so an old score isn't comparable
    base = card_run(accepted, device=device, out=out_dir / f"{accepted.name}.json")["score"]
    cand = card_run(candidate, device=device, out=out_dir / f"cand_{candidate.parent.parent.name}.json")["score"]
    card = {"baseline": base, "candidate": cand}
    if cand < base:
        return False, f"report card got worse ({cand} vs {base})", card
    return True, f"promoted (report card {cand} vs {base})", card


def _acquire_cycle_lock(ev: EventStore):
    """Hold run/autonomy/cycle.lock for the whole cycle via fcntl.flock.

    The kernel drops the lock when this process dies (even SIGKILL), so a
    killed run never leaves a stale lock. Returns (locked: bool, fh|None).
    """
    LOCK_PATH = AUTONOMY_DIR / "cycle.lock"
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    fh = open(LOCK_PATH, "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        _emit(ev, "CYCLE", "cycle locked by another run, skipping", severity="info")
        return False, None
    return True, fh


def run_once(ev: EventStore | None = None, force: bool = False) -> dict:
    ev = ev or EventStore()
    cfg = load_config()
    state = LifecycleState()
    d = state.get()

    locked, lock_fh = _acquire_cycle_lock(ev)
    if not locked:
        return {"ok": True, "skipped": True, "reason": "locked"}

    try:
        if not d.get("enabled") or d.get("paused") or is_paused():
            _emit(ev, "CYCLE", "autonomy paused/disabled, skipping", {"paused": d.get("paused") or is_paused()}, severity="info")
            return {"ok": True, "skipped": True, "reason": "paused/disabled"}

        report = observe(ev, cfg)
        if not report["go"] and not force:
            _emit(ev, "SYSTEM", f"not safe to train: {report['reason']}", report)
            return {"ok": True, "skipped": True, "reason": report["reason"], "report": report}

        accepted = _accepted_record()
        if not accepted or not Path(accepted.get("path", "")).exists():
            boot = _bootstrap_accepted(ev)
            if boot is None:
                return {"ok": False, "error": "no accepted model"}
            accepted = boot

        # pick the first unconverged, data-ready objective (skips converged / not-ready)
        objective, skip_reason = next_unconverged_objective(state.converged_objectives(), cfg.get("objective_priority"))
        if objective is None:
            _emit(ev, "CYCLE", f"no unconverged objective: {skip_reason}", {"reason": skip_reason})
            return {"ok": True, "skipped": True, "reason": skip_reason}

        # current recipe-ladder rung (persisted; advanced only on forgetting rejection)
        rung = state.recipe_rung()
        recipe = recipe_rung(cfg, rung)
        if ladder_exhausted(cfg, rung):
            # top rung already tried; mark the objective converged and move on
            if cfg.get("converge_on_top_rung_reject", True):
                rec = {"converged_at": time.time(), "generation": accepted.get("generation"),
                       "reason": "reject at top rung", "metrics": accepted.get("evals")}
                state.mark_converged(objective.id, rec)
                _emit(ev, "EVAL", f"objective {objective.id} converged", rec, severity="info")
                return {"ok": True, "skipped": True, "reason": f"objective {objective.id} converged"}
            _emit(ev, "CYCLE", "recipe ladder exhausted; deferring (long interval)", {"rung": rung}, severity="warning")
            return {"ok": True, "skipped": True, "reason": "ladder exhausted", "rung": rung}

        # ---- a 438M lesson writes ~5 GB: with a nearly full disk every try fails at save time ----
        import shutil
        free_gb = shutil.disk_usage(CKPT_DIR).free / 1e9
        if free_gb < MIN_FREE_GB:
            _emit(ev, "CYCLE", f"disk nearly full ({free_gb:.1f} GB free, need {MIN_FREE_GB}); skipping lesson",
                  {"free_gb": round(free_gb, 1)}, severity="warning")
            return {"ok": True, "skipped": True, "reason": "disk full"}

        # ---- resume an in-progress cycle left by a previous crash/kill ----
        in_progress = d.get("in_progress")
        resume = False
        cycle_id = None
        if in_progress and in_progress.get("objective") == objective.id:
            cand_dir = Path(in_progress["candidate_dir"])
            cand_run = cand_dir / f"{objective.id}_run"
            if (cand_run / "latest.json").exists() and not _resumable(cand_run):
                # a half-written checkpoint (killed mid-save, disk full) would fail forever: drop it
                _emit(ev, "CYCLE", f"dropping unresumable candidate {cand_dir.name}", severity="warning")
                import shutil
                shutil.rmtree(cand_dir, ignore_errors=True)
                state.set(**{"in_progress": None})
            elif (cand_run / "latest.json").exists():
                resume = True
                candidate_dir = cand_dir
                candidate_run = cand_run
                cycle_id = in_progress.get("cycle_id")
                rung = in_progress.get("recipe_rung", rung)
                recipe = in_progress.get("recipe", recipe)
                _emit(ev, "CYCLE", f"resuming in-progress cycle {cycle_id} from {cand_run.name}",
                      {"candidate_dir": str(cand_dir), "rung": rung})

        if not resume:
            candidate_dir = CKPT_DIR / f"cand_{int(time.time())}"
            candidate_dir.mkdir(parents=True, exist_ok=True)
            candidate_run = candidate_dir / f"{objective.id}_run"
            cycle_id = f"c{int(time.time())}"
            # persist in-progress record so a crash/kill can resume this exact candidate
            state.set(**{"in_progress": {"cycle_id": cycle_id, "objective": objective.id,
                                         "candidate_dir": str(candidate_dir), "recipe": recipe,
                                         "recipe_rung": rung, "started_at": time.time()}})

        # baseline eval of the accepted model (deterministic, evaluated once per cycle)
        baseline = _eval_objective(objective, Path(accepted["path"]), cfg)
        _emit(ev, "EVAL", f"baseline eval of accepted model", {"objective": objective.id, "evals": baseline["evals"]})

        retries = 0
        max_retries = cfg["max_train_retries"]
        result = None
        while retries <= max_retries:
            try:
                result = _run_trainer(cfg, objective, accepted, candidate_run, recipe, ev, resume=resume)
            except subprocess.TimeoutExpired:
                _emit(ev, "CYCLE", f"trainer timed out (retry {retries})", severity="warning")
                result = {"ok": False, "rc": "timeout"}
            if result.get("ok"):
                break
            if resume and retries >= max_retries:
                break
            retries += 1
            state.touch_metric("retries_used")
            _emit(ev, "CYCLE", f"retry {retries}/{max_retries} after failure", {"last": result})
            time.sleep(cfg["retry_backoff_seconds"])

        if not result or not result.get("ok"):
            state.touch_metric("candidates_rejected")
            _emit(ev, "CYCLE", "candidate training failed after retries; accepted model unchanged",
                  {"retries": retries}, severity="error")
            return {"ok": False, "error": "training failed", "accepted_unchanged": True}

        # candidate checkpoint dir (trainer writes step_NNNNNN under candidate_run)
        candidate_ckpt = _latest_step_dir(candidate_run)
        if candidate_ckpt is None:
            _emit(ev, "CYCLE", "no candidate checkpoint produced", severity="error")
            state.touch_metric("candidates_rejected")
            return {"ok": False, "error": "no checkpoint", "accepted_unchanged": True}

        if not resume:
            baseline = _eval_objective(objective, Path(accepted["path"]), cfg)
        cand_evals = _eval_objective(objective, candidate_ckpt, cfg)["evals"]
        decision, reason, notes = _promote_decision(objective, baseline["evals"], cand_evals, cfg)
        if decision and objective.id == "chat":
            decision, reason, card = _report_card_gate(Path(accepted["path"]), candidate_ckpt)
            notes["report_card"] = card
            _emit(ev, "EVAL", f"report card {card.get('candidate')} vs {card.get('baseline')}", card)

        cycle_rec = {
            "cycle_id": cycle_id,
            "objective": objective.id,
            "started_at": in_progress.get("started_at", time.time()) if resume else time.time(),
            "accepted_before": {"path": accepted["path"], "step": accepted.get("step")},
            "candidate": {"path": str(candidate_ckpt), "step": candidate_ckpt.name},
            "evals": cand_evals,
            "baseline": baseline["evals"],
            "decision": "promote" if decision else "reject",
            "reason": reason,
            "notes": notes,
            "recipe": recipe,
            "recipe_rung": rung,
            "resumed": resume,
            "completed_at": time.time(),
        }

        # clear the in-progress record only after the decision is durably written
        state.set(**{"in_progress": None})

        if decision:
            # copy candidate into accepted/ so it is the durable accepted generation
            promoted_dir = ACCEPTED_DIR / f"gen_{cycle_rec['cycle_id']}"
            import shutil
            if promoted_dir.exists():
                shutil.rmtree(promoted_dir)
            shutil.copytree(candidate_ckpt, promoted_dir)
            new_accepted = {
                "generation": f"SLAB-G{int(time.time())}",
                "step": candidate_ckpt.name,
                "path": str(promoted_dir),
                "promoted_at": time.time(),
                "objective": objective.id,
                "val_loss": cand_evals.get(f"{objective.eval}:val", {}).get("val_loss"),
                "bits_per_char": cand_evals.get(f"{objective.eval}:val", {}).get("bits_per_char"),
                "evals": cand_evals,
            }
            _save_accepted(new_accepted)
            state.set_accepted(new_accepted)
            state.touch_metric("candidates_promoted")
            # keep the winning recipe as the new baseline rung (don't reset to aggressive)
            _emit(ev, "CYCLE", f"PROMOTED candidate {candidate_ckpt.name}", cycle_rec)
            # a promote at the most-conservative (top) rung means the objective
            # has effectively converged: record it and move on next cycle
            if cfg.get("converge_on_top_rung_reject", True) and rung >= ladder_len(cfg) - 1:
                state.mark_converged(objective.id, {
                    "converged_at": time.time(), "generation": new_accepted["generation"],
                    "reason": "promote at top rung", "metrics": cand_evals,
                })
                _emit(ev, "EVAL", f"objective {objective.id} converged (top-rung promote)", {"rung": rung}, severity="info")
        else:
            state.touch_metric("candidates_rejected")
            # advance the ladder on any reject: repeating the same failing recipe forever taught nothing
            if True:
                nxt = rung + 1
                state.set_recipe_rung(nxt)
                _emit(ev, "CYCLE", f"rejection -> gentler recipe, ladder rung {nxt}", {"rung": nxt})
                # reject at the top rung also means converged (most-conservative recipe failed)
                if cfg.get("converge_on_top_rung_reject", True) and rung >= ladder_len(cfg) - 1:
                    state.mark_converged(objective.id, {
                        "converged_at": time.time(), "generation": accepted["generation"],
                        "reason": "top-rung reject: " + reason, "metrics": cand_evals,
                    })
                    _emit(ev, "EVAL", f"objective {objective.id} converged (top-rung reject)", {"rung": rung}, severity="info")
            _emit(ev, "CYCLE", f"REJECTED candidate {candidate_ckpt.name}: {reason}", cycle_rec, severity="warning")

        # the decision is recorded (and a winner copied into accepted/): drop the candidate's
        # 2-5 GB of checkpoints so rejected cycles can't fill the disk
        import shutil
        if candidate_run.parent.name.startswith("cand_"):
            # keep the lesson's progress log for the learning page (tiny), drop the checkpoints
            hist = candidate_run / "history.jsonl"
            if hist.exists():
                keep = CKPT_DIR / "lessons" / candidate_run.parent.name / candidate_run.name
                keep.mkdir(parents=True, exist_ok=True)
                shutil.copy2(hist, keep / "history.jsonl")
            shutil.rmtree(candidate_run.parent, ignore_errors=True)
        state.touch_metric("candidates_trained")
        state.touch_metric("cycles_completed")
        state.append_cycle(cycle_rec)
        _emit(ev, "CYCLE", "cycle complete", {"decision": cycle_rec["decision"], "reason": reason})

        return {"ok": True, "cycle": cycle_rec}
    finally:
        if lock_fh is not None:
            try:
                fcntl.flock(lock_fh, fcntl.LOCK_UN)
            except Exception:
                pass
            lock_fh.close()


def _resumable(run_dir: Path) -> bool:
    """The candidate's newest checkpoint has weights, meta and its tokenizer file."""
    step = _latest_step_dir(run_dir)
    if step is None or not (step / "model.safetensors").exists():
        return False
    try:
        meta = json.loads((step / "meta.json").read_text())
    except (OSError, ValueError):
        return False
    tok = meta.get("tokenizer_file")
    return not tok or (step / tok).exists()


def _latest_step_dir(run_dir: Path) -> Path | None:
    from packages.model.checkpoint import latest
    return latest(run_dir)


def _schedule_next(cfg: dict, state: LifecycleState):
    """Write the next-run timestamp so the daemon (and dashboard) know when to wake.

    When the recipe ladder is exhausted, fall back to the long interval so we
    don't spin a pointless recipe every few minutes.
    """
    state = LifecycleState()  # fresh read: a long-lived cached copy would overwrite this cycle's writes (recipe rung)
    d = state.get()
    rung = state.recipe_rung()
    if ladder_exhausted(cfg, rung):
        mins = cfg.get("exhausted_interval_minutes", cfg["cycle_interval_minutes"])
    else:
        mins = cfg["cycle_interval_minutes"]
    d["next_run_at"] = time.time() + mins * 60
    state.save()


def daily_report(ev: EventStore | None = None, force: bool = False) -> dict:
    """Write today's report to run/autonomy/report.json and the event log (once per day)."""
    ev = ev or EventStore()
    state = LifecycleState()
    d = state.get()
    now = time.time()
    if not force and now - d.get("last_report_at", 0) < 24 * 3600:
        return {"ok": True, "skipped": True}
    report = {
        "ts": now,
        "accepted": d.get("accepted"),
        "metrics": d.get("metrics"),
        "cycles_today": [c for c in d.get("cycles", []) if now - c.get("completed_at", 0) < 24 * 3600],
    }
    rep_path = AUTONOMY_DIR / "report.json"
    rep_path.parent.mkdir(parents=True, exist_ok=True)
    (rep_path.with_suffix(".tmp")).write_text(json.dumps(report, indent=2))
    (rep_path.with_suffix(".tmp")).replace(rep_path)
    d["last_report_at"] = now
    state.save()
    _emit(ev, "REPORT", "daily autonomy report written", {"path": str(rep_path), "metrics": report["metrics"]})
    return {"ok": True, "report": report}


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="run one full cycle then exit")
    ap.add_argument("--force", action="store_true", help="ignore resource guards (for testing)")
    ap.add_argument("--interval", type=int, default=None, help="override cycle interval (minutes)")
    args = ap.parse_args()

    ev = EventStore()
    _emit(ev, "SYSTEM", "autonomy daemon starting", {"once": args.once, "force": args.force})
    if args.once:
        run_once(ev, force=args.force)
        daily_report(ev, force=True)
        return

    cfg = load_config()
    if args.interval:
        cfg["cycle_interval_minutes"] = args.interval
    state = LifecycleState()
    while True:
        try:
            run_once(ev, force=args.force)
            cfg = load_config()  # pick up config edits without a restart
            if args.interval:
                cfg["cycle_interval_minutes"] = args.interval
            _schedule_next(cfg, state)
            daily_report(ev)
        except Exception as e:
            _emit(ev, "SYSTEM", f"cycle crashed: {e}", {"error": str(e)}, severity="error")
        time.sleep(cfg["cycle_interval_minutes"] * 60)


if __name__ == "__main__":
    main()
