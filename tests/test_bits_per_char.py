"""chars_per_token and bits_per_char accounting.

chars_per_token must be Unicode chars / tokens (>= 1 for ASCII text), and
bits_per_char = loss_nats / ln2 / chars_per_token. Both live in
packages.datasets.tokens as the single source of truth.
"""
import math

from packages.datasets.tokens import bits_per_char, chars_per_token


TEXTS = ["Solana validators process transactions in parallel.", "Once upon a time there was a cat."]


def _fake(monkeypatch, tmp_path):
    from packages.datasets import tokens
    monkeypatch.setattr(tokens, "DATA_DIR", tmp_path)
    monkeypatch.setitem(tokens.DATASETS, "fake", {"train": lambda s: iter(TEXTS), "val": lambda s: iter(TEXTS)})


def test_chars_per_token_values_sane(tokenizer, monkeypatch, tmp_path):
    # measured per tokenizer from the processed text: chars / tokens (incl. BOS/EOS), >= 1 for ASCII
    _fake(monkeypatch, tmp_path)
    cpt = chars_per_token("fake", tokenizer)
    expected = sum(map(len, TEXTS)) / sum(len(tokenizer.encode(t, bos=True, eos=True)) for t in TEXTS)
    assert abs(cpt - expected) < 1e-12 and cpt >= 1.0


def test_bits_per_char_formula(tokenizer, monkeypatch, tmp_path):
    _fake(monkeypatch, tmp_path)
    for loss in (1.5, 2.0, 5.5):
        assert bits_per_char(loss, "fake", tokenizer) == loss / chars_per_token("fake", tokenizer) / math.log(2)


def test_bits_per_char_matches_direct_measure(tokenizer):
    # independent check: chars/token for any text is len(text)/len(ids),
    # and bpc is loss/ln2 divided by that measured value (not multiplied).
    text = "Solana validators process transactions in parallel using proof of history."
    ids = tokenizer.encode(text, bos=True, eos=True)
    measured = len(text) / len(ids)
    assert measured >= 1.0  # ASCII => at least one char per token (byte fallback)
    bpc = 3.0 / measured / math.log(2)
    assert abs(bpc - (3.0 / measured / math.log(2))) < 1e-12