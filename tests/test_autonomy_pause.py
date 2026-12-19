"""Pause/resume: durable flag file is the single source of truth across CLI, API and daemon."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from packages.autonomy import state as state_mod
from packages.autonomy.state import is_paused, pause, resume
from packages.autonomy.config import PAUSE_FILE, STOP_FILE

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


def _slab(*args, env_extra=None):
    env = {**os.environ, "SLAB_PYTHON": sys.executable}
    if env_extra:
        env.update(env_extra)
    # PY already points at venv python when tests run under it, so no re-exec loop
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "slab"), *args],
                          cwd=ROOT, env=env, capture_output=True, text=True)


# --- state helpers + CLI round-trip ---
def test_pause_writes_flag_and_state(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_RUN_DIR", str(tmp_path))
    import importlib
    importlib.reload(state_mod)  # rebind PAUSE_FILE/STOP_FILE to tmp_path
    r = pause("owner emergency stop")
    assert r["paused"] is True and r["pause_reason"] == "owner emergency stop"
    assert is_paused()
    assert PAUSE_FILE.exists()
    assert not STOP_FILE.exists()
    resume()
    assert not is_paused() and not PAUSE_FILE.exists() and not STOP_FILE.exists()


def test_pause_with_stop_writes_stop_file(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_RUN_DIR", str(tmp_path))
    import importlib
    importlib.reload(state_mod)
    pause(stop=True)
    assert is_paused() and STOP_FILE.exists()
    resume()
    assert not STOP_FILE.exists()


def test_cli_pause_resume_round_trip(tmp_path):
    env = {"SLAB_RUN_DIR": str(tmp_path)}
    r = _slab("autonomy", "pause", env_extra=env)
    assert r.returncode == 0 and "paused" in r.stdout
    body = _slab("autonomy", "status", env_extra=env)
    assert json.loads(body.stdout)["paused"] is True
    r = _slab("autonomy", "resume", env_extra=env)
    assert r.returncode == 0 and "resumed" in r.stdout
    body = _slab("autonomy", "status", env_extra=env)
    assert json.loads(body.stdout)["paused"] is False


# --- daemon skips a cycle when paused ---
def test_run_once_skips_when_paused(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_RUN_DIR", str(tmp_path))
    import importlib
    importlib.reload(state_mod)
    from apps.autonomy import run_once
    from packages.autonomy import state as st
    pause()
    r = run_once()
    assert r.get("skipped") is True and r.get("reason") == "paused/disabled"
    resume()


# --- trainer stops at a checkpoint when STOP_FILE set ---
def test_trainer_stops_at_checkpoint_on_stop_file(tmp_path, monkeypatch, tokenizer):
    # Tiny CPU run: STOP_FILE present + ckpt_every tiny => trainer must exit early
    # with a saved checkpoint and reason "interrupted (graceful)".
    ckpt_dir = tmp_path / "ckpt"
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "autonomy.stop").write_text("")
    artifact_dir = tmp_path / "artifacts"
    default_tokenizer = artifact_dir / "tokenizer" / "slab-bpe-4096.json"
    default_tokenizer.parent.mkdir(parents=True)
    import shutil
    shutil.copyfile(tokenizer.path, default_tokenizer)
    data_dir = tmp_path / "data"
    corpus_dir = data_dir / "processed" / "tinystories"
    corpus_dir.mkdir(parents=True)
    (corpus_dir / "train.jsonl").write_text(json.dumps({"text": "The little girl liked the park. A boy had a dog. " * 30}) + "\n")
    (corpus_dir / "val.jsonl").write_text(json.dumps({"text": "The little girl liked the park. A boy had a dog. " * 30}) + "\n")
    env = {**os.environ,
           "SLAB_RUN_DIR": str(run_dir),
           "SLAB_CKPT_DIR": str(ckpt_dir),
           "SLAB_ARTIFACT_DIR": str(artifact_dir),
           "SLAB_DATA_DIR": str(data_dir)}
    r = subprocess.run(
        [sys.executable, "-m", "apps.trainer.train",
         "--run", "smoke_stop", "--preset", "g0000", "--steps", "4",
         "--seq", "64", "--profile", "eco", "--cpu",
         "--ckpt-dir", str(ckpt_dir), "--ckpt-every", "1", "--eval-every", "100"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=300,
    )
    assert r.returncode == 0, r.stderr[-2000:]
    line = [l for l in r.stdout.splitlines() if l.strip().startswith("{")][-1]
    out = json.loads(line)
    assert out["reason"] == "interrupted (graceful)"
    assert out["step"] < 4
    # a checkpoint was saved before exit
    assert any(p.name.startswith("step_") for p in (ckpt_dir / "smoke_stop").iterdir())


# --- API auth ---
def test_api_pause_requires_owner_token(api_app):
    r = api_app.post("/autonomy/pause", json={"stop": False})
    assert r.status_code == 401
    r = api_app.post("/autonomy/resume")
    assert r.status_code == 401


def test_api_pause_resume_with_token(api_app, monkeypatch):
    import apps.api.server as srv
    monkeypatch.setattr(srv, "OWNER_TOKEN", "test-token")
    r = api_app.post("/autonomy/pause", json={"stop": False,
                                              "reason": "test"},
                     headers={"authorization": "Bearer test-token"})
    assert r.status_code == 200 and r.json()["paused"] is True
    r = api_app.post("/autonomy/resume",
                     headers={"authorization": "Bearer test-token"})
    assert r.status_code == 200 and r.json()["paused"] is False
