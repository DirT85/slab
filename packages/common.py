"""Shared paths and small helpers."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("SLAB_DATA_DIR", ROOT / "data"))
CKPT_DIR = Path(os.environ.get("SLAB_CKPT_DIR", ROOT / "checkpoints"))
ARTIFACT_DIR = Path(os.environ.get("SLAB_ARTIFACT_DIR", ROOT / "artifacts"))
RUN_DIR = Path(os.environ.get("SLAB_RUN_DIR", ROOT / "run"))
DB_PATH = Path(os.environ.get("SLAB_DB", RUN_DIR / "slab.db"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
