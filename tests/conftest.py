"""Shared fixtures: isolated data dirs so tests never touch real checkpoints/db.

Env vars are set at module level (before packages.common is imported) because
packages.common binds DATA_DIR/CKPT_DIR/RUN_DIR/DB_PATH at import time.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Isolate before any packages.* import happens anywhere in the test session.
_TMP_ROOT = Path(tempfile.mkdtemp(prefix="slab-tests-"))
os.environ["SLAB_RUN_DIR"] = str(_TMP_ROOT / "run")
os.environ["SLAB_CKPT_DIR"] = str(_TMP_ROOT / "checkpoints")
os.environ["SLAB_DATA_DIR"] = str(_TMP_ROOT / "data")
os.environ["SLAB_ARTIFACT_DIR"] = str(_TMP_ROOT / "artifacts")
os.environ["SLAB_DB"] = str(_TMP_ROOT / "run" / "test.db")
os.environ["SLAB_OWNER_TOKEN"] = "test-owner-token"
# Never let tests find the owner's real Helius key (or any env-provided one).
os.environ["SLAB_HELIUS_KEY_FILE"] = str(_TMP_ROOT / "no-helius.key")
os.environ.pop("SLAB_HELIUS_KEY", None)
os.environ.pop("SLAB_HELIUS_OPT_IN", None)
(_TMP_ROOT / "run").mkdir()
(_TMP_ROOT / "checkpoints").mkdir()

import apps.api.server as srv  # noqa: E402  (must come after env setup)


@pytest.fixture()
def api_app():
    from fastapi.testclient import TestClient
    srv._gen = None  # fresh generator state per test
    srv._gen_err = None
    yield TestClient(srv.APP)
    srv._gen = None  # don't leak a loaded model into later tests


@pytest.fixture(scope="session")
def tiny_corpus():
    return ["The little girl liked the park. ", "A boy had a dog. ", "She was happy today. "] * 8


@pytest.fixture(scope="session")
def tokenizer(tiny_corpus):
    from packages.tokenizer.bpe import SlabTokenizer, train
    out = _TMP_ROOT / "artifacts" / "tokenizer" / "slab-bpe-512.json"
    train(tiny_corpus, vocab_size=512, out=out)
    return SlabTokenizer(out)


@pytest.fixture(scope="session")
def tokenized_corpus(tokenizer, tiny_corpus):
    import numpy as np
    ids: list[int] = []
    for t in tiny_corpus:
        ids.append(1)  # BOS
        ids.extend(tokenizer.encode(t))
        ids.append(2)  # EOS
    return np.asarray(ids, dtype=np.uint16)


@pytest.fixture()
def checkpoint(api_app, tokenizer):
    """A real checkpoint dir under the isolated CKPT_DIR, loadable by SlabGenerator."""
    import torch
    from packages.common import CKPT_DIR
    from packages.model.checkpoint import save
    from packages.model.slab_model import SlabConfig, SlabModel

    cfg = SlabConfig(vocab_size=512, dim=64, n_layers=2, n_heads=2, max_seq_len=32)
    model = SlabModel(cfg)
    run_dir = CKPT_DIR / "testrun"
    run_dir.mkdir(parents=True, exist_ok=True)
    yield save(run_dir / "step_000010", model, step=10, extra={"tokenizer_path": str(tokenizer.path)})
    import shutil
    shutil.rmtree(run_dir, ignore_errors=True)  # keep the isolated dir clean between tests