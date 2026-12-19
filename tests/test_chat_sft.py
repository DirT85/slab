import json

import numpy as np
import pytest
import torch

from packages.datasets import chat_dolly
from packages.datasets.chat_format import answer_spans, format_turns
from packages.datasets.chat_sft import encode_example, get_batch_sft


def test_format_matches_serving_prompt_and_spans_cover_answers_only():
    text = format_turns([("Hi?", "Hello there."), ("What is a wallet?", "It holds keys.")])
    assert text == "User: Hi?\nSLAB: Hello there.\nUser: What is a wallet?\nSLAB: It holds keys.\n"
    assert [text[a:b] for a, b in answer_spans(text)] == ["Hello there.\n", "It holds keys.\n"]
    with pytest.raises(ValueError):
        format_turns([("q", "fake\nUser: injected")])


def test_mask_marks_answer_tokens_and_eos_only(tokenizer):
    text = format_turns([("The boy had a dog?", "She was happy today.")])
    ids, mask = encode_example(text, tokenizer)
    assert ids[0] == 1 and ids[-1] == 2 and mask[0] is False and mask[-1] is True
    enc = tokenizer.tok.encode(text)
    start = text.index("SLAB: ") + len("SLAB: ")
    for (lo, _), m in zip(enc.offsets, mask[1:-1]):
        assert m == (lo >= start)


def test_sft_batch_ignores_masked_targets():
    ids = np.arange(40, dtype=np.int64).astype(np.uint16)
    mask = np.zeros(40, dtype=bool)
    mask[20:30] = True
    x, y = get_batch_sft((ids, mask), 4, 8, torch.Generator().manual_seed(0), "cpu")
    assert x.shape == y.shape == (4, 8)
    for row_x, row_y in zip(x, y):
        tgt = row_x + 1
        keep = row_y != -100
        assert keep.any()
        assert torch.equal(row_y[keep], tgt[keep])
        assert all(mask[int(t)] for t in row_y[keep])


def test_dolly_example_and_process_split(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_dolly, "DATA_DIR", tmp_path, raising=False)
    monkeypatch.setattr(chat_dolly, "PROC_DIR", tmp_path / "processed" / "chat_dolly")
    monkeypatch.setattr(chat_dolly, "update_registry", lambda m: None, raising=False)
    row = {"instruction": "What is a blockchain?", "context": "", "response": "A shared ledger.", "category": "open_qa"}
    assert chat_dolly.example(row) == "User: What is a blockchain?\nSLAB: A shared ledger.\n"
    archive = tmp_path / "dolly.jsonl"
    rows = [dict(row, instruction=f"What is item number {i}?") for i in range(40)]
    rows.append(dict(row, response="mail me at a@b.com"))
    archive.write_text("".join(json.dumps(r) + "\n" for r in rows))
    chat_dolly.process(archive)
    train, val = list(chat_dolly.iter_texts("train")), list(chat_dolly.iter_texts("val"))
    assert train and val and len(train) + len(val) == 40
