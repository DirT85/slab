"""Answer-only SFT token stream with masks aligned to the serving chat format."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import numpy as np
import torch

from packages.common import DATA_DIR
from packages.datasets.chat_format import answer_spans
from packages.datasets.tokens import iter_docs

CHAT_DATASETS = frozenset({'chat_oasst', 'chat_oasst1', 'chat_dolly', 'chat_slab', 'chat_docs_qa', 'chat_math', 'chat_casual'})
# SLAB must not learn to call itself another assistant: drop chats where the answer claims another identity
OTHER_IDENTITY = re.compile(r'open ?assistant|openai|chatgpt|laion|\bgpt-?[34]|language model (?:created|trained|developed) by', re.I)
SFT_VERSION = 'v2'


def encode_example(text: str, tok) -> tuple[list[int], list[bool]]:
    text = text.rstrip('\n') + '\n'
    spans = answer_spans(text)
    encoding = tok.tok.encode(text)
    ids = [1, *encoding.ids, 2]  # BOS and EOS separate packed conversations
    mask = [False]
    for start, end in encoding.offsets:
        mask.append(any(start >= lo and start < hi for lo, hi in spans))
    mask.append(True)  # EOS is the final stop target
    if not any(mask):
        raise ValueError('example has no answer targets')
    return ids, mask


def _cache_path(dataset: str, split: str, tok) -> Path:
    source = DATA_DIR / 'processed' / dataset / f'{split}.jsonl'
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()[:12] if source.exists() else 'fixture'
    return DATA_DIR / 'tokens' / f'sft_{SFT_VERSION}_{dataset}_{split}_{tok.sha256[:12]}_{source_hash}.npz'


def tokenize_sft(dataset: str, split: str, tok) -> tuple[np.ndarray, np.ndarray]:
    if dataset not in CHAT_DATASETS:
        raise ValueError(f'not a chat dataset: {dataset}')
    cache = _cache_path(dataset, split, tok)
    if cache.exists():
        with np.load(cache) as saved:
            return saved['ids'], saved['mask']
    ids, mask = [], []
    for text in iter_docs(dataset, split):
        if dataset != 'chat_slab' and OTHER_IDENTITY.search(text):
            continue
        example_ids, example_mask = encode_example(text, tok)
        ids.extend(example_ids)
        mask.extend(example_mask)
    if len(ids) < 3 or not any(mask):
        raise ValueError(f'empty answer-only split: {dataset}:{split}')
    result = np.asarray(ids, dtype=np.uint16), np.asarray(mask, dtype=np.bool_)
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(cache, ids=result[0], mask=result[1])
    return result


def get_batch_sft(data: tuple[np.ndarray, np.ndarray], batch: int, seq: int,
                  gen: torch.Generator, device: str):
    ids, mask = data
    if len(ids) <= seq + 1:
        raise ValueError('SFT split shorter than sequence length')
    starts = []
    for _ in range(batch):
        for _attempt in range(100):
            start = int(torch.randint(0, len(ids) - seq, (1,), generator=gen))
            if mask[start + 1:start + seq + 1].any():
                starts.append(start)
                break
        else:
            raise ValueError('no answer targets in sampled SFT windows')
    x = np.stack([ids[i:i + seq].astype(np.int64) for i in starts])
    y = np.stack([np.where(mask[i + 1:i + seq + 1], ids[i + 1:i + seq + 1].astype(np.int64), -100) for i in starts])
    return (torch.from_numpy(x).to(device, non_blocking=True),
            torch.from_numpy(y).to(device, non_blocking=True))
