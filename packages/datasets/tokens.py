"""Dataset-agnostic token arrays, cached on disk and keyed by tokenizer hash.

The trainer and the autonomy cycle both need the same token streams; centralising
them here keeps bits/char accounting and split naming consistent everywhere.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from packages.common import DATA_DIR
from packages.datasets.solana_docs import iter_texts as solana_texts
from packages.datasets.anchor_docs import iter_texts as anchor_texts
from packages.datasets.program_examples import iter_texts as examples_texts
from packages.datasets.chat_oasst import iter_texts as chat_texts
from packages.datasets.chat_oasst1 import iter_texts as chat_oasst1_texts
from packages.datasets.chat_dolly import iter_texts as chat_dolly_texts
from packages.datasets.chat_slab import iter_texts as chat_slab_texts
from packages.datasets.chat_docs_qa import iter_texts as chat_docs_qa_texts
from packages.datasets.chat_casual import iter_texts as chat_casual_texts
from packages.datasets.chat_math import iter_texts as chat_math_texts
from packages.datasets.spl_token_docs import iter_texts as token_docs_texts
from packages.datasets.solana_dev_guides import iter_texts as dev_guides_texts
from packages.datasets.tinystories import iter_texts as stories_texts

DATASETS = {
    "tinystories": {"train": stories_texts, "val": stories_texts},
    "solana_docs": {"train": solana_texts, "val": solana_texts},
    "anchor_docs": {"train": anchor_texts, "val": anchor_texts},
    "program_examples": {"train": examples_texts, "val": examples_texts},
    "chat_oasst": {"train": chat_texts, "val": chat_texts},
    "chat_oasst1": {"train": chat_oasst1_texts, "val": chat_oasst1_texts},
    "chat_dolly": {"train": chat_dolly_texts, "val": chat_dolly_texts},
    "chat_slab": {"train": chat_slab_texts, "val": chat_slab_texts},
    "chat_docs_qa": {"train": chat_docs_qa_texts, "val": chat_docs_qa_texts},
    "chat_casual": {"train": chat_casual_texts, "val": chat_casual_texts},
    "chat_math": {"train": chat_math_texts, "val": chat_math_texts},
    "spl_token_docs": {"train": token_docs_texts, "val": token_docs_texts},
    "solana_dev_guides": {"train": dev_guides_texts, "val": dev_guides_texts},
}


def iter_docs(dataset: str, split: str):
    """Yield text documents for a dataset + split."""
    if dataset not in DATASETS:
        raise KeyError(f"unknown dataset {dataset!r}; have {list(DATASETS)}")
    return DATASETS[dataset][split](split)


def tokenize(dataset: str, split: str, tok) -> np.ndarray:
    """Tokenize a dataset split once and cache as uint16 .npy (vocab < 65536)."""
    cache = DATA_DIR / "tokens" / f"{dataset}_{split}_{tok.sha256[:12]}.npy"
    if cache.exists():
        return np.load(cache)
    cache.parent.mkdir(parents=True, exist_ok=True)
    ids: list[int] = []
    n_chars = 0
    for text in iter_docs(dataset, split):
        n_chars += len(text)
        ids.extend(tok.encode(text, bos=True, eos=True))
    arr = np.asarray(ids, dtype=np.uint16)
    np.save(cache, arr)
    _write_chars(dataset, split, tok, n_chars, len(ids))
    return arr


def _chars_cache(dataset: str, split: str, tok) -> Path:
    return DATA_DIR / "tokens" / f"{dataset}_{split}_{tok.sha256[:12]}.chars.json"


def _write_chars(dataset: str, split: str, tok, n_chars: int, n_tokens: int) -> None:
    import json

    p = _chars_cache(dataset, split, tok)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"chars": n_chars, "tokens": n_tokens}))


def chars_per_token(dataset: str, tok=None) -> float:
    """Average Unicode chars per token for this dataset split and tokenizer.

    Computed from the same processed text the token arrays are built from, so it
    is correct for whichever tokenizer produced the tokens (32k vs 4096 differ).
    """
    if tok is None:
        from packages.tokenizer.bpe import SlabTokenizer

        tok = SlabTokenizer()
    import json

    p = _chars_cache(dataset, "val", tok)
    if not p.exists():
        arr = tokenize(dataset, "val", tok)
        if not p.exists():  # token cache predates chars accounting: count chars, reuse token count
            _write_chars(dataset, "val", tok, sum(len(t) for t in iter_docs(dataset, "val")), len(arr))
    rec = json.loads(p.read_text())
    if rec["tokens"] == 0:
        return 1.0
    return rec["chars"] / rec["tokens"]


def bits_per_char(loss_per_token: float, dataset: str, tok=None) -> float:
    """Convert natural-log loss/token to bits/char: loss_nats / ln2 / chars_per_token."""
    return loss_per_token / chars_per_token(dataset, tok) / math.log(2)
