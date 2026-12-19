"""SLAB API: real health checks, SSE event stream, local generation, train control via subprocess.

Binds 127.0.0.1 only. Owner controls (POST /train/*) require SLAB_OWNER_TOKEN env var.
Run: .venv/bin/python -m apps.api.server [--port 8000]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

import torch
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from packages.common import CKPT_DIR, ROOT, RUN_DIR
from packages.inference.generate import SlabGenerator
from packages.model.checkpoint import latest
from packages.telemetry.events import EventStore
from packages.telemetry.gpu import gpu_stats

APP = FastAPI(title="SLAB API", version="0.0.1")
OWNER_TOKEN = os.environ.get("SLAB_OWNER_TOKEN", "")
RUNS_FILE = RUN_DIR / "runs.json"
STATIC_DIR = ROOT / "apps" / "web" / "static"
_gen: SlabGenerator | None = None
_gen_err: str | None = None


@APP.get("/autonomy")
async def autonomy():
    """Nervous System lifecycle state for the dashboard."""
    from packages.autonomy.state import LifecycleState
    d = LifecycleState().get()
    return {"enabled": d.get("enabled"), "paused": d.get("paused"),
            "pause_reason": d.get("pause_reason"), "accepted": d.get("accepted"),
            "current_cycle": d.get("current"), "metrics": d.get("metrics"),
            "cycles": d.get("cycles", [])[:20], "next_run_at": d.get("next_run_at")}


class PauseRequest(BaseModel):
    stop: bool = False
    reason: str = "owner emergency stop"


@APP.post("/autonomy/pause")
def autonomy_pause(request: Request, body: PauseRequest | None = None):
    from packages.autonomy.state import pause
    _owner_ok(request)
    return pause(reason=body.reason if body else "owner emergency stop", stop=bool(body and body.stop))


@APP.post("/autonomy/resume")
def autonomy_resume(request: Request):
    from packages.autonomy.state import resume
    _owner_ok(request)
    return resume()


def _runs() -> dict:
    return json.loads(RUNS_FILE.read_text()) if RUNS_FILE.exists() else {}


def _save_runs(r: dict) -> None:
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    RUNS_FILE.write_text(json.dumps(r, indent=2))


@APP.get("/health")
async def health():
    """Functional checks, not process liveness: can we load the newest checkpoint, does NVML answer, is the event DB writable?"""
    out = {"ok": True, "checks": {}}
    ev = EventStore()

    def ck(name, fn):
        t0 = time.time()
        try:
            detail = fn()
            out["checks"][name] = {"ok": True, "ms": round((time.time() - t0) * 1000), **detail}
        except Exception as e:
            out["checks"][name] = {"ok": False, "error": str(e)[:200]}
            out["ok"] = False

    def ck_ckpt():
        run = latest(CKPT_DIR)
        if run is None:
            raise RuntimeError("no checkpoints found")
        from packages.model.checkpoint import load
        model, meta, _ = load(run, device="cpu", verify=True)
        return {"run": run.name, "step": meta["step"], "params": sum(p.numel() for p in model.parameters())}

    def ck_nvml():
        g = gpu_stats()
        if not g.get("available"):
            raise RuntimeError(g.get("error", "NVML unavailable"))
        return {k: g[k] for k in ("name", "temp_c", "util_pct", "vram_used_mb") if k in g}

    def ck_events():
        eid = ev.emit("SYSTEM", "health probe write", {"probe": True})
        return {"event_id": eid}

    ck("checkpoint_load", ck_ckpt)
    ck("nvml_gpu", ck_nvml)
    ck("event_store", ck_events)
    ck("torch_cuda", lambda: {"available": torch.cuda.is_available(),
                              "device": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None})
    return out


@APP.get("/status")
async def status():
    runs = _runs()
    newest = latest(CKPT_DIR)
    meta = json.loads((newest / "meta.json").read_text()) if newest else None
    # trainer liveness + progress from runs.json and the run's history.jsonl
    trainer_pid, step, train_loss, val_loss, tokens = None, None, None, None, None
    for run, r in runs.items():
        if r.get("pid") and _train_running(run):
            trainer_pid = r["pid"]
        hist = CKPT_DIR / run / "history.jsonl"
        if hist.exists():
            try:
                # resume runs append to the same file, so pick the highest step, not the last line
                best = None
                for line in hist.read_text().strip().splitlines():
                    row = json.loads(line)
                    if row.get("loss") is not None and (best is None or row["step"] >= best["step"]):
                        best = row
                if best:
                    step, train_loss = best.get("step"), best.get("loss")
                    val_loss = best.get("val_loss", val_loss)
                    tokens = best.get("tokens", tokens)
            except Exception:
                pass
    if step is None and meta is not None:
        step = meta.get("step")
    if val_loss is None and meta is not None:
        val_loss = meta.get("val_loss")
    return {"runs": runs, "newest_checkpoint": str(newest) if newest else None, "checkpoint_meta": meta,
            "trainer_pid": trainer_pid, "step": step, "train_loss": train_loss, "val_loss": val_loss,
            "tokens": tokens,
            "generation": meta.get("generation") if meta else None,
            "gpu": gpu_stats(), "generation_loaded": _gen is not None, "inference_error": _gen_err}


@APP.get("/history")
async def history(limit: int = Query(200, ge=1, le=2000)):
    """Training/val loss history from every run's history.jsonl, merged by step."""
    rows: list[dict] = []
    for run_dir in sorted(CKPT_DIR.glob("*/")) if CKPT_DIR.exists() else []:
        hist = run_dir / "history.jsonl"
        if not hist.exists():
            continue
        for line in hist.read_text().strip().splitlines():
            try:
                r = json.loads(line)
            except Exception:
                continue
            step = r.get("step")
            if step is None:
                continue
            if r.get("val_loss") is not None:
                rows.append({"step": step, "val_loss": r["val_loss"], "is_train": False})
            if r.get("loss") is not None:
                rows.append({"step": step, "train_loss": r["loss"], "is_train": True})
    rows.sort(key=lambda r: r["step"])
    return rows[-limit:]


@APP.get("/events")
async def events(request: Request, after: int = 0):
    async def stream():
        ev = EventStore()
        cursor = after
        yield f"data: {json.dumps({'type': 'hello', 'after': cursor})}\n\n"
        while True:
            if await request.is_disconnected():
                break
            rows = ev.since(after_id=cursor, limit=500)
            for r in rows:
                cursor = r["id"]
                yield f"data: {json.dumps(r)}\n\n"
            await asyncio.sleep(1.0)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class GenRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=2200)
    max_new_tokens: int = Field(default=96, ge=1, le=512)
    temperature: float = Field(default=0.8, ge=0.0, le=2.0)
    top_p: float = Field(default=0.95, gt=0.0, le=1.0)
    run: str | None = None
    stop: str | None = Field(default=None, max_length=100)


@APP.post("/generate")
async def generate(req: GenRequest):
    global _gen, _gen_err
    from packages.model.checkpoint import serving_checkpoint
    want = latest(CKPT_DIR / req.run) if req.run else serving_checkpoint(CKPT_DIR)
    if _gen is not None and want is not None and Path(getattr(_gen, "run", want)) != Path(want):
        _gen = None  # a new brain was accepted/adopted: reload it
    if _gen is None:
        ck = want
        if ck is None:
            raise HTTPException(503, "no trained checkpoint available yet")
        _gen = SlabGenerator(ck, device="auto-cpu")  # keep GPU for the desktop/LM Studio
        EventStore().emit("SYSTEM", f"Loaded model for inference from {ck.name}", {"run": str(ck)}, generation="SLAB-G0000")
    try:
        r = await asyncio.to_thread(_gen.sample, req.prompt, req.max_new_tokens, req.temperature, req.top_p,
                                    stop=req.stop)
    except Exception as e:
        raise HTTPException(500, f"inference failed: {e}")
    EventStore().emit("SYSTEM", "Generation served", {"tok_s": round(r.tok_s, 1), "ttft_s": round(r.ttft_s, 3),
                                                       "new_tokens": len(r.token_ids)}, generation="SLAB-G0000")
    return {"text": r.text, "tok_s": r.tok_s, "ttft_s": r.ttft_s, "model_step": r.model_step}


def _owner_ok(request: Request) -> None:
    from apps.api.admin import session_ok
    if session_ok(request):  # logged in on the admin page
        return
    if not OWNER_TOKEN or request.headers.get("authorization") != f"Bearer {OWNER_TOKEN}":
        raise HTTPException(401, "owner token required")


def _train_running(run: str) -> bool:
    r = _runs().get(run)
    if not r or not r.get("pid"):
        return False
    try:
        with open(f"/proc/{r['pid']}/stat") as f:
            if f.read().split()[2] == "Z":  # zombie: exited but not reaped -> not running
                return False
        os.kill(r["pid"], 0)
        return True
    except (ProcessLookupError, FileNotFoundError):
        return False


class TrainRequest(BaseModel):
    run: str = "g0000"
    steps: int = Field(default=2000, ge=1, le=1_000_000)
    profile: str = "balanced"
    preset: str = "g0000"
    resume: bool = False


@APP.post("/train/start")
async def train_start(req: TrainRequest, request: Request):
    _owner_ok(request)
    if _train_running(req.run):
        raise HTTPException(409, f"run {req.run} already running")
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    log = open(RUN_DIR / f"{req.run}.log", "ab")
    cmd = [sys.executable, "-m", "apps.trainer.train", "--run", req.run, "--steps", str(req.steps),
           "--profile", req.profile, "--preset", req.preset] + (["--resume"] if req.resume else [])
    p = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    runs = _runs(); runs[req.run] = {"pid": p.pid, "started": time.time(), "steps": req.steps, "profile": req.profile}
    _save_runs(runs)
    EventStore().emit("TRAIN", f"Training started via API: run={req.run} steps={req.steps} profile={req.profile}",
                      {"pid": p.pid}, job=f"train:{req.run}")
    return {"pid": p.pid, "log": str(log.name)}


@APP.post("/train/stop")
async def train_stop(request: Request, run: str = Query("g0000")):
    _owner_ok(request)
    r = _runs().get(run)
    if not r or not _train_running(run):
        raise HTTPException(404, f"run {run} not running")
    (RUN_DIR / f"{run}.stop").write_text("1")  # trainer polls this each step
    os.kill(r["pid"], 2)  # SIGINT: trainer saves checkpoint then exits
    EventStore().emit("TRAIN", f"Stop requested for run={run}", {"pid": r["pid"]}, job=f"train:{run}")
    return {"stopping": True}


from apps.api.chain_routes import router as chain_router  # noqa: E402
from apps.api.genesis_routes import router as genesis_router  # noqa: E402
from apps.api.chat_routes import router as chat_router  # noqa: E402
from apps.api.forensics_routes import router as forensics_router  # noqa: E402
from apps.api.learning_routes import router as learning_router  # noqa: E402
from apps.api.ledger_routes import router as ledger_router  # noqa: E402
from apps.api.admin import router as admin_router  # noqa: E402
from apps.api.plans import router as plans_router  # noqa: E402
from apps.api.wallet import router as wallet_router  # noqa: E402

APP.include_router(chain_router)
APP.include_router(genesis_router)
APP.include_router(chat_router)
APP.include_router(forensics_router)
APP.include_router(learning_router)
APP.include_router(ledger_router)
APP.include_router(admin_router)
APP.include_router(plans_router)
APP.include_router(wallet_router)

@APP.middleware("http")
async def _revalidate_pages(request, call_next):
    """Phones cached old CSS and mixed it with new HTML: make browsers re-check page files (cheap 304s)."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


APP.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@APP.get("/")
async def index():
    return FileResponse(STATIC_DIR / "chat.html")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()
    import uvicorn
    uvicorn.run(APP, host="127.0.0.1", port=a.port, log_level="warning")
