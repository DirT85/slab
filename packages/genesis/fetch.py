"""Reconstruct a model from devnet account reads only."""
import json

import torch

from packages.genesis.pack import decode, digest, encode, unpack_model
from packages.genesis.rpc import RPC
from packages.genesis.store import record_data


def fetch(rpc: RPC, manifest_address: str):
    manifest = json.loads(record_data(rpc, manifest_address))
    pieces = []
    for item in manifest["chunks"]:
        piece = record_data(rpc, item["address"])
        if len(piece) != item["size"] or digest(piece) != item["sha256"]:
            raise ValueError(f"chunk hash mismatch: {item['address']}")
        pieces.append(piece)
    blob = b"".join(pieces)
    model = unpack_model(blob, manifest)
    return model, manifest


@torch.inference_mode()
def generate(model, prompt: str, max_new_tokens=40):
    model.eval()
    ids = encode(prompt)[:model.cfg.max_seq_len - 1]
    if not ids:
        ids = [1]
    out = []
    for _ in range(max_new_tokens):
        if len(ids) >= model.cfg.max_seq_len:
            break
        logits, _ = model(torch.tensor([ids], dtype=torch.long))
        token = int(logits[0, -1].argmax())
        if token == 2:
            break
        out.append(token)
        ids.append(token)
    return decode(out)
