import math

import numpy as np
import pytest
import torch

from packages.model.slab_model import PRESETS, SlabConfig, SlabModel


def test_forward_shape_and_loss():
    cfg = SlabConfig(vocab_size=512, dim=64, n_layers=2, n_heads=2, max_seq_len=32)
    m = SlabModel(cfg)
    x = torch.randint(0, 512, (2, 16))
    y = x.clone()
    logits, loss = m(x, y)
    assert logits.shape == (2, 16, 512)
    # untrained model on self-target should sit near ln(vocab) = ln(512) ≈ 6.24
    assert abs(loss.item() - math.log(512)) < 1.5


def test_preset_g0000_is_small():
    cfg = PRESETS["g0000"]
    m = SlabModel(cfg)
    n = sum(p.numel() for p in m.parameters())
    assert 1_000_000 < n < 10_000_000  # ~4.3M


def test_causal_mask_suffix_invariant():
    cfg = SlabConfig(vocab_size=64, dim=32, n_layers=1, n_heads=2, max_seq_len=16)
    m = SlabModel(cfg)
    x = torch.randint(0, 56, (1, 8))  # keep +7 below vocab_size 64
    with torch.no_grad():
        a = m(x)[0][0, 3].clone()
    x2 = x.clone(); x2[0, 4:] += 7  # change only the FUTURE positions
    with torch.no_grad():
        b = m(x2)[0][0, 3]
    assert torch.allclose(a, b, atol=1e-5)


def test_deterministic_same_seed():
    cfg = SlabConfig(vocab_size=64, dim=32, n_layers=1, n_heads=2, max_seq_len=16)
    torch.manual_seed(0); m1 = SlabModel(cfg)
    torch.manual_seed(0); m2 = SlabModel(cfg)
    x = torch.randint(0, 64, (1, 8))
    assert torch.allclose(m1(x)[0], m2(x)[0])