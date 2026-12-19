import numpy as np
import pytest

from packages.tokenizer.bpe import SlabTokenizer


def test_roundtrip(tokenizer):
    text = "The little girl smiled and ran to the park. She was happy."
    ids = tokenizer.encode(text, bos=True, eos=True)
    assert ids[0] == 1 and ids[-1] == 2
    assert tokenizer.decode(ids[1:-1]).strip() == text.strip()


def test_vocab_bounded(tokenizer):
    # M0 constraint: vocab stays at 4096 (uint16 token stream)
    assert tokenizer.vocab_size <= 4096
    ids = tokenizer.encode("a " * 500)
    assert all(0 <= i < 4096 for i in ids)


def test_deterministic(tokenizer):
    a = tokenizer.encode("Once upon a time, there was a robot.")
    b = tokenizer.encode("Once upon a time, there was a robot.")
    assert a == b


def test_unknown_chars_fall_back(tokenizer):
    ids = tokenizer.encode("hello ✓✓✓ world")
    assert len(ids) > 0 and all(isinstance(i, int) for i in ids)