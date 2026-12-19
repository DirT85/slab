"""Adopting a new base model: compared by bits/char across tokenizers; never adopts a worse model;
refuses during a cycle; resets objective convergence on adoption. Plus tokenizer-aware loading."""
import fcntl
import json

import numpy as np

from packages.autonomy import adopt as adopt_mod
from packages.autonomy.state import LifecycleState


def _evals(bpc: dict) -> dict:
    return {f"{k}:val": {"val_loss": v * 2, "bits_per_char": v} for k, v in bpc.items()}


def _setup(tmp_path, monkeypatch, cand_bpc, acc_bpc):
    import apps.autonomy as auto
    monkeypatch.setattr(auto, "ACCEPTED_DIR", tmp_path / "accepted")
    acc = tmp_path / "old"; acc.mkdir()
    cand = tmp_path / "web" / "step_000100"; cand.mkdir(parents=True)
    (cand / "meta.json").write_text(json.dumps({"generation": "SLAB-W125M", "step": 100}))
    s = LifecycleState()
    s.set_accepted({"generation": "SLAB-G1", "path": str(acc)})
    s.mark_converged("solana-docs", {"reason": "test"})

    def fake_eval(path, specs, device=None, iters=20):
        return {"evals": _evals(cand_bpc if "web" in str(path) else acc_bpc)}
    return cand, fake_eval


SETS = ["tinystories", "solana_docs", "anchor_docs", "program_examples"]


def test_adopts_when_better_on_solana_and_resets_convergence(tmp_path, monkeypatch):
    cand, ev = _setup(tmp_path, monkeypatch, dict(zip(SETS, [0.9, 1.2, 1.3, 1.4])), dict(zip(SETS, [0.8, 1.5, 1.6, 1.7])))
    r = adopt_mod.adopt_base(cand, evaluate=ev)
    assert r["adopted"] is True and r["generation"] == "SLAB-W125M"
    s = LifecycleState().get()
    assert s["accepted"]["generation"] == "SLAB-W125M" and s["accepted"]["replaced"] == "SLAB-G1"
    assert s["converged"] == {} and s["recipe_rung"] == 0
    assert (tmp_path / "accepted" / "base_web_step_000100" / "meta.json").exists()


def test_refuses_worse_model(tmp_path, monkeypatch):
    cand, ev = _setup(tmp_path, monkeypatch, dict(zip(SETS, [0.7, 1.6, 1.6, 1.6])), dict(zip(SETS, [0.9, 1.5, 1.5, 1.5])))
    r = adopt_mod.adopt_base(cand, evaluate=ev)
    assert r["adopted"] is False and "not better" in r["reason"]
    assert LifecycleState().get()["accepted"]["generation"] == "SLAB-G1"
    assert "solana-docs" in LifecycleState().converged_objectives()


def test_refuses_better_average_that_hides_a_worse_book(tmp_path, monkeypatch):
    # mean is better (1.30 < 1.33) but solana_docs got worse
    cand, ev = _setup(tmp_path, monkeypatch, dict(zip(SETS, [0.9, 1.6, 1.1, 1.2])), dict(zip(SETS, [0.9, 1.5, 1.2, 1.3])))
    r = adopt_mod.adopt_base(cand, evaluate=ev)
    assert r["adopted"] is False and "solana_docs" in r["reason"]


def test_dry_run_changes_nothing(tmp_path, monkeypatch):
    cand, ev = _setup(tmp_path, monkeypatch, dict(zip(SETS, [0.9, 1.0, 1.0, 1.0])), dict(zip(SETS, [0.9, 1.5, 1.5, 1.5])))
    r = adopt_mod.adopt_base(cand, evaluate=ev, dry_run=True)
    assert r["adopted"] is False and "would adopt" in r["reason"]
    assert LifecycleState().get()["accepted"]["generation"] == "SLAB-G1"


def test_refuses_while_cycle_locked(tmp_path, monkeypatch):
    from packages.autonomy.config import AUTONOMY_DIR
    cand, ev = _setup(tmp_path, monkeypatch, dict(zip(SETS, [0.9, 1.0, 1.0, 1.0])), dict(zip(SETS, [0.9, 1.5, 1.5, 1.5])))
    AUTONOMY_DIR.mkdir(parents=True, exist_ok=True)
    with open(AUTONOMY_DIR / "cycle.lock", "a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = adopt_mod.adopt_base(cand, evaluate=ev)
    assert r["adopted"] is False and "cycle is running" in r["reason"]


def test_web_checkpoint_loads_its_own_tokenizer_and_generates(tmp_path, monkeypatch):
    """A tiny apps.pretrain checkpoint is self-contained: tokenizer from its dir, inference works."""
    from tests.test_pretrain_web import _prepare
    from apps.pretrain import train as pt
    from packages.model.tokenizer_loader import tokenizer_from_checkpoint
    _, m = _prepare(tmp_path / "data", monkeypatch)
    monkeypatch.setitem(pt.PRESETS, "unit", dict(vocab_size=m["tokenizer"]["vocab_size"], dim=32,
                                                  n_layers=2, n_heads=2, max_seq_len=32))
    out = tmp_path / "run"
    pt.main(["--data", str(tmp_path / "data"), "--out", str(out), "--preset", "unit", "--micro-batch", "4",
             "--tokens-per-step", "128", "--eval-iters", "1", "--warmup", "2", "--max-steps", "3"])
    ck = sorted(out.glob("step_*"))[-1]
    tok = tokenizer_from_checkpoint(ck)
    assert tok.vocab_size == m["tokenizer"]["vocab_size"] and tok.sha256 == m["tokenizer"]["sha256"]
    from packages.inference.generate import SlabGenerator
    g = SlabGenerator(ck, device="cpu")
    assert g.tok.sha256 == tok.sha256


def test_chars_per_token_for_preexisting_token_cache(tmp_path, monkeypatch):
    """Old token caches have no chars sidecar: computed on demand, not a crash."""
    from packages.datasets import tokens
    monkeypatch.setattr(tokens, "DATA_DIR", tmp_path)
    monkeypatch.setitem(tokens.DATASETS, "fake", {"train": lambda s: iter(["abcd" * 5]), "val": lambda s: iter(["abcd" * 5])})

    class Tok:
        sha256 = "f" * 64
        def encode(self, text, bos=False, eos=False):
            return [1] * 5
    (tmp_path / "tokens").mkdir()
    np.save(tmp_path / "tokens" / f"fake_val_{'f' * 12}.npy", np.ones(5, dtype=np.uint16))
    assert tokens.chars_per_token("fake", Tok()) == 20 / 5


def test_serving_checkpoint_prefers_accepted(tmp_path, monkeypatch):
    from packages.model import checkpoint as ck
    acc = tmp_path / "accepted" / "gen_x"; acc.mkdir(parents=True); (acc / "model.safetensors").write_bytes(b"x")
    hi = tmp_path / "web125m" / "step_009999"; hi.mkdir(parents=True); (hi / "model.safetensors").write_bytes(b"x")

    class S:
        def get(self):
            return {"accepted": {"path": str(acc)}}
    import packages.autonomy.state as st
    monkeypatch.setattr(st, "LifecycleState", lambda: S())
    assert ck.serving_checkpoint(tmp_path) == acc

    class Empty:
        def get(self):
            return {}
    monkeypatch.setattr(st, "LifecycleState", lambda: Empty())
    assert ck.serving_checkpoint(tmp_path) == hi
