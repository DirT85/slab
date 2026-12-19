import json

import torch

from packages.model.checkpoint import latest, load, save
from packages.model.slab_model import SlabConfig, SlabModel


def _model():
    cfg = SlabConfig(vocab_size=64, dim=32, n_layers=1, n_heads=2, max_seq_len=16)
    return SlabModel(cfg)


def test_save_load_roundtrip(tmp_path):
    m = _model()
    x = torch.randint(0, 64, (1, 8))
    with torch.no_grad():
        before = m(x)[0]
    p = save(tmp_path / "g" / "step_7", m, step=7, extra={"source": "test"})
    m2, meta, state = load(p)
    with torch.no_grad():
        after = m2(x)[0]
    assert torch.allclose(before, after)
    assert meta["step"] == 7 and meta["generation"] == "SLAB-G0000"
    assert meta["config"]["vocab_size"] == 64


def test_latest_and_corruption(tmp_path):
    m = _model()
    save(tmp_path / "g" / "step_5", m, step=5)
    p9 = save(tmp_path / "g" / "step_9", m, step=9)
    assert latest(tmp_path / "g").name == "step_9"
    # tamper with weights -> load must refuse
    (p9 / "model.safetensors").write_bytes(b"corrupt")
    try:
        load(p9)
        raise AssertionError("expected integrity failure")
    except ValueError as e:
        assert "integrity" in str(e)


def test_latest_empty(tmp_path):
    assert latest(tmp_path) is None