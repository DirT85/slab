"""Train a deliberately small Genesis model on the existing local TinyStories slice, CPU only."""
import json
from pathlib import Path

import torch

from packages.genesis.pack import encode
from packages.model.checkpoint import save
from packages.model.slab_model import SlabConfig, SlabModel


def train(source: Path, out: Path, steps=200):
    torch.manual_seed(1701)
    torch.set_num_threads(2)
    texts = []
    with source.open() as stream:
        for line in stream:
            texts.append(json.loads(line)["text"])
            if len(texts) == 128:
                break
    if not texts:
        raise ValueError("empty training source")
    ids = torch.tensor([i for story in texts for i in encode(story) + [2]], dtype=torch.long)
    cfg = SlabConfig(vocab_size=259, dim=32, n_layers=1, n_heads=2, max_seq_len=128)
    model = SlabModel(cfg).cpu()
    model.generation = "SLAB-GENESIS-TINY"
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.002)
    gen = torch.Generator().manual_seed(1701)
    for step in range(steps):
        offsets = torch.randint(0, len(ids) - 65, (16,), generator=gen)
        batch = torch.stack([ids[i:i + 64] for i in offsets])
        target = torch.stack([ids[i + 1:i + 65] for i in offsets])
        _, loss = model(batch, target)
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
        if (step + 1) % 50 == 0:
            print(f"step {step + 1}: loss {loss.item():.4f}", flush=True)
    save(out, model, step=steps, extra={"generation": model.generation,
                                        "training_source": str(source), "training_stories": len(texts),
                                        "training_bytes": len(ids), "final_loss": float(loss.detach())})
    return out
