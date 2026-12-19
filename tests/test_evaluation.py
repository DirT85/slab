"""Tests for M1 evaluation infrastructure (packages.evaluation) and config-file loading."""
import json

import pytest

from packages.model.checkpoint import save
from packages.model.slab_model import SlabConfig, SlabModel


def _tiny_model():
    cfg = SlabConfig(vocab_size=64, dim=32, n_layers=1, n_heads=2, max_seq_len=16)
    return SlabModel(cfg), cfg


def test_eval_returns_metrics(tmp_path, monkeypatch):
    """evaluate_checkpoint returns loss/ppl/step/params on a real saved checkpoint."""
    from packages.tokenizer.bpe import train

    tok_path = train(["once upon a time there was a cat"] * 20, vocab_size=64, out=tmp_path / "tok.json")
    m, cfg = _tiny_model()
    p = save(tmp_path / "g" / "step_3", m, step=3, extra={"tokenizer_path": str(tok_path)})
    from packages.evaluation import evaluate_checkpoint

    # use a small in-memory val set instead of touching the real dataset
    import numpy as np

    monkeypatch.setattr("packages.evaluation._val_data", lambda tok: np.zeros((256,), dtype=np.uint16))
    res = evaluate_checkpoint(p, device="cpu", iters=2, batch=2, seq=8, seed=0)
    assert "val_loss" in res and "perplexity" in res
    assert res["step"] == 3
    assert res["num_params"] == m.num_params()
    assert res["perplexity"] == pytest.approx(2.718 ** res["val_loss"], rel=0.01)


def test_load_config_overrides_model(tmp_path):
    """Config file's model section is parsed into a valid SlabConfig."""
    cfgfile = tmp_path / "m1.json"
    cfgfile.write_text(json.dumps({"model": {"dim": 640, "n_layers": 10, "n_heads": 10},
                                   "train": {"steps": 50, "seq": 256}}))
    with open(cfgfile) as f:
        cjson = json.load(f)
    cfg = SlabConfig(**{**{"vocab_size": 4096, "max_seq_len": 512}, **cjson["model"]})
    assert cfg.dim == 640 and cfg.n_layers == 10
    m = SlabModel(cfg)
    assert m.num_params() > 0


def test_eval_cli_module_exists():
    """`python -m packages.evaluation` must resolve (the __main__ entry point)."""
    import importlib.util
    spec = importlib.util.find_spec("packages.evaluation.__main__")
    assert spec is not None


def test_eval_seq_defaults_to_checkpoint_max_seq(tmp_path, monkeypatch):
    """When seq is not given, evaluate_checkpoint uses the checkpoint's max_seq_len."""
    from packages.tokenizer.bpe import train
    from packages.evaluation import evaluate_checkpoint

    tok_path = train(["once upon a time there was a cat"] * 20, vocab_size=64, out=tmp_path / "tok.json")
    m, cfg = _tiny_model()  # max_seq_len=16
    p = save(tmp_path / "g" / "step_1", m, step=1, extra={"tokenizer_path": str(tok_path)})
    import numpy as np
    monkeypatch.setattr("packages.evaluation._val_data", lambda tok: np.zeros((256,), dtype=np.uint16))
    res = evaluate_checkpoint(p, device="cpu", iters=1, batch=2, seed=0)  # seq omitted
    assert res["seq"] == 16  # from checkpoint config, not the 256 default