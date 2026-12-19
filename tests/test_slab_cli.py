"""slab CLI honors SLAB_RUN_DIR and creates the autonomy dir before converge lock."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SLAB = ROOT / "scripts" / "slab"


def _run(*argv, env_extra=None):
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, str(SLAB), *argv], env=env,
                          capture_output=True, text=True, cwd=ROOT)


def test_autonomy_status_reads_slab_run_dir(tmp_path):
    run_dir = tmp_path / "run"
    r = _run("autonomy", "status", env_extra={"SLAB_RUN_DIR": str(run_dir)})
    assert r.returncode == 0, r.stderr
    # fresh isolated dir -> no state; status reports nulls rather than the repo's real values
    body = json.loads(r.stdout)
    assert body["accepted"] is None
    # no state blob got created in the isolated dir (status is read-only)
    assert not (run_dir / "autonomy" / "state.json").exists()


def test_converge_creates_autonomy_dir_and_writes_isolated_state(tmp_path):
    run_dir = tmp_path / "run"
    r = _run("autonomy", "converge", "--objective", "solana-docs",
             env_extra={"SLAB_RUN_DIR": str(run_dir)})
    assert r.returncode == 0, r.stderr
    body = json.loads(r.stdout)
    assert body["converged"] == "solana-docs"
    assert (run_dir / "autonomy" / "state.json").exists()
    assert "solana-docs" in (run_dir / "autonomy" / "state.json").read_text()
    assert (run_dir / "autonomy" / "cycle.lock").exists()