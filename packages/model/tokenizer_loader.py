"""Load the tokenizer a checkpoint was trained with, verified by sha256.

Every checkpoint dir carries its own tokenizer (named in meta.json under
`tokenizer_file`, with `tokenizer_sha256`). Old 4096-vocab checkpoints predate
this and have no such keys, so they fall back to the original artifact.
"""
from __future__ import annotations

import json
from pathlib import Path

from packages.common import sha256_file
from packages.tokenizer.bpe import DEFAULT_PATH, SlabTokenizer


class LedgerByteTokenizer:
    """Byte-based ledger generations carry their entire vocabulary in the format."""
    vocab_size = 259

    def encode(self, text, bos=False, eos=False):
        from packages.genesis.pack import encode
        ids = encode(text)
        return (ids if bos else ids[1:]) + ([2] if eos else [])

    def decode(self, ids):
        from packages.genesis.pack import decode
        return decode(ids)


def tokenizer_from_checkpoint(ckpt_dir: Path) -> SlabTokenizer | LedgerByteTokenizer:
    """Return the tokenizer named by the checkpoint's meta, sha-verified.

    Raises ValueError on a sha mismatch, and FileNotFoundError if the named
    tokenizer file is missing. Falls back to the 4096 default when the meta has
    no tokenizer_file (pre-tokenizer-aware checkpoints).
    """
    meta_path = Path(ckpt_dir) / "meta.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    if meta.get("tokenizer_kind") == "utf8-bytes-v1":
        return LedgerByteTokenizer()
    tok_file = meta.get("tokenizer_file")
    if not tok_file:
        # pre-tokenizer-aware checkpoints: honour an explicit tokenizer_path, else the 4096 default
        legacy = meta.get("tokenizer_path")
        return SlabTokenizer(legacy if legacy and Path(legacy).exists() else DEFAULT_PATH)
    tok_path = Path(ckpt_dir) / tok_file
    if not tok_path.exists():
        raise FileNotFoundError(f"tokenizer {tok_path} missing from checkpoint {ckpt_dir}")
    expected = meta.get("tokenizer_sha256")
    if expected:
        actual = sha256_file(tok_path)
        if actual != expected:
            raise ValueError(
                f"tokenizer sha mismatch for {tok_path}: expected {expected}, got {actual}"
            )
    return SlabTokenizer(tok_path)
