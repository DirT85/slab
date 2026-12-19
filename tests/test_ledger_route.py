import json

from fastapi.testclient import TestClient


def test_ledger_status_bins_and_totals(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_RUN_DIR", str(tmp_path))
    d = tmp_path / "ledger"
    d.mkdir()
    confirmed = {str(i): {"signature": f"sig{i}", "slot": 100 + i} for i in range(0, 600)}
    pending = {"600": "sigp"}
    (d / "abc.json").write_text(json.dumps({
        "upload_id": "abc", "generation": "SLAB-W235M", "piece_count": 1000, "piece_size": 1009,
        "blob_size": 1_009_000, "confirmed": confirmed, "pending": pending, "spent_lamports": 3_000_000,
        "anchor": "Anchor111", "status": "publishing", "started_at": 1, "updated_at": 61}))
    (d / "junk.json").write_text("{not json")
    from apps.api.server import APP
    r = TestClient(APP).get("/ledger/status").json()
    assert r["network"] == "devnet" and len(r["uploads"]) == 1
    u = r["uploads"][0]
    assert u["pieces_done"] == 600 and u["pieces_total"] == 1000 and u["pieces_sent"] == 1
    assert u["spent_sol"] == 0.003 and u["bytes_done"] == 600 * 1009
    assert len(u["bins"]) <= 240 and sum(b["size"] for b in u["bins"]) == 1000
    assert sum(b["done"] for b in u["bins"]) == 600
    assert u["bins"][0]["link"].endswith("?cluster=devnet") and "sig0" in u["bins"][0]["link"]


def test_ledger_status_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_RUN_DIR", str(tmp_path))
    from apps.api.server import APP
    assert TestClient(APP).get("/ledger/status").json() == {"network": "devnet", "uploads": []}
