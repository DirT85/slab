"""GET /learning: snapshot of the learning loop; tolerates an empty state and reads live run progress."""
import json

from fastapi.testclient import TestClient

from apps.api.server import APP
from packages.common import CKPT_DIR


def test_learning_snapshot_empty_then_live():
    c = TestClient(APP)
    d = c.get("/learning").json()
    for k in ("accepted", "cycles", "live", "events", "gpu", "now"):
        assert k in d
    run = CKPT_DIR / "cand_1" / "solana-docs_run"
    run.mkdir(parents=True, exist_ok=True)
    rows = [{"step": 0, "evals": {"solana_docs:val": {"val_loss": 5.4}}},
            {"step": 10, "total_steps": 100, "loss": 5.0, "tokens_per_s": 1000, "val_loss": None},
            {"step": 50, "total_steps": 100, "loss": 3.0, "tokens_per_s": 1000, "val_loss": 3.5}]
    (run / "history.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    live = c.get("/learning").json()["live"]
    assert live["step"] == 50 and live["total_steps"] == 100 and live["active"] is True
    assert live["val_curve"] == [{"step": 50, "val_loss": 3.5}]
    assert live["start_evals"] == {"solana_docs:val": 5.4}


def test_learning_shows_pretrain_run():
    c = TestClient(APP)
    run = CKPT_DIR / "web125m"
    run.mkdir(parents=True, exist_ok=True)
    rows = [{"step": 10, "total_steps": 100, "loss": 7.5, "tokens_per_s": 1000, "train_seconds": 100, "tokens_seen": 2621440},
            {"step": 20, "total_steps": 100, "loss": 6.9, "tokens_per_s": 1000, "train_seconds": 200, "tokens_seen": 5242880, "val_loss": 6.8}]
    (run / "history.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    p = c.get("/learning").json()["pretrain"]
    assert p["step"] == 20 and p["active"] is True and p["done"] is False
    assert p["eta_hours"] == round(80 * 10 / 3600, 1)
    assert p["val_curve"] == [{"step": 20, "val_loss": 6.8}]


def test_learning_shows_local_and_pod_runs():
    import os, time
    c = TestClient(APP)
    rows = [{"step": 20, "total_steps": 100, "loss": 6.9, "tokens_per_s": 1000, "train_seconds": 200, "tokens_seen": 5242880}]
    for name in ("web125m", "web235m-pod"):
        d = CKPT_DIR / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "history.jsonl").write_text(json.dumps(rows[0]))
    old = time.time() - 60
    os.utime(CKPT_DIR / "web125m" / "history.jsonl", (old, old))
    runs = c.get("/learning").json()["pretrain_runs"]
    assert [r["run"] for r in runs][:2] == ["web235m-pod", "web125m"]
    assert [r["where"] for r in runs][:2] == ["Rented GPU", "Your GPU"]
