"""Deterministic int8 serialization of SLAB weights."""
import hashlib
import json
from pathlib import Path

import torch

from packages.model.checkpoint import load
from packages.model.slab_model import SlabConfig, SlabModel

CHUNK_SIZE = 8192
TOKENIZER_SPEC = {"kind": "utf8-bytes-v1", "pad": 0, "bos": 1, "eos": 2, "byte_offset": 3}


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(text):
    return [1] + [b + 3 for b in text.encode("utf-8")]


def decode(ids):
    return bytes(i - 3 for i in ids if 3 <= i <= 258).decode("utf-8", errors="replace")


def pack_model(model: SlabModel, generation="SLAB-GENESIS", parent=None, tokenizer_json=None):
    if model.cfg.vocab_size != 259 and tokenizer_json is None:
        raise ValueError("non-byte models require tokenizer JSON")
    blob = bytearray()
    layout = []
    for name, tensor in sorted(model.state_dict().items()):
        if name == "lm_head.weight" and model.cfg.tie_embeddings:
            continue
        arr = tensor.detach().to(device="cpu", dtype=torch.float32).contiguous()
        scale = max(float(arr.abs().max()) / 127, 1e-12)
        raw = torch.clamp(torch.round(arr / scale), -127, 127).to(torch.int8).numpy().tobytes()
        layout.append({"name": name, "shape": list(arr.shape), "offset": len(blob), "length": len(raw), "scale": scale})
        blob.extend(raw)
    weights_size = len(blob)
    if tokenizer_json is not None:
        from tokenizers import Tokenizer
        if Tokenizer.from_str(tokenizer_json.decode()).get_vocab_size() != model.cfg.vocab_size:
            raise ValueError("tokenizer vocabulary mismatch")
        blob.extend(tokenizer_json)
    chunks = [bytes(blob[i:i + CHUNK_SIZE]) for i in range(0, len(blob), CHUNK_SIZE)]
    manifest = {"format": "slab-int8-v1", "generation": generation, "parent": parent,
                "config": json.loads(model.cfg.to_json()),
                "tokenizer": TOKENIZER_SPEC if tokenizer_json is None else {"kind": "tokenizers-json-v1", "size": len(tokenizer_json)},
                "tokenizer_sha256": digest(canonical(TOKENIZER_SPEC)) if tokenizer_json is None else digest(tokenizer_json),
                "weights_size": weights_size, "layout": layout,
                "blob_size": len(blob), "blob_sha256": digest(blob),
                "chunk_size": CHUNK_SIZE, "chunks": [{"size": len(c), "sha256": digest(c)} for c in chunks]}
    return bytes(blob), manifest


def unpack_model(blob: bytes, manifest: dict):
    tokenizer = manifest["tokenizer"]
    if tokenizer == TOKENIZER_SPEC:
        if digest(canonical(tokenizer)) != manifest["tokenizer_sha256"]:
            raise ValueError("tokenizer hash mismatch")
    elif tokenizer.get("kind") == "tokenizers-json-v1":
        raw = blob[manifest["weights_size"]:]
        if len(raw) != tokenizer["size"] or digest(raw) != manifest["tokenizer_sha256"]:
            raise ValueError("tokenizer hash mismatch")
        from tokenizers import Tokenizer
        if Tokenizer.from_str(raw.decode()).get_vocab_size() != manifest["config"]["vocab_size"]:
            raise ValueError("tokenizer vocabulary mismatch")
    else:
        raise ValueError("unsupported tokenizer")
    if len(blob) != manifest["blob_size"] or digest(blob) != manifest["blob_sha256"]:
        raise ValueError("blob hash mismatch")
    chunks = [blob[i:i + manifest["chunk_size"]] for i in range(0, len(blob), manifest["chunk_size"])]
    if len(chunks) != len(manifest["chunks"]):
        raise ValueError("chunk count mismatch")
    for c, meta in zip(chunks, manifest["chunks"]):
        if len(c) != meta["size"] or digest(c) != meta["sha256"]:
            raise ValueError("chunk hash mismatch")
    cfg = SlabConfig.from_dict(manifest["config"])
    model = SlabModel(cfg)
    state = model.state_dict()
    names = {x["name"] for x in manifest["layout"]}
    expected = set(state) - ({"lm_head.weight"} if cfg.tie_embeddings else set())
    if names != expected or len(names) != len(manifest["layout"]):
        raise ValueError("tensor layout mismatch")
    cursor = 0
    for item in manifest["layout"]:
        name = item["name"]
        length = state[name].numel()
        if item["offset"] != cursor or item["length"] != length or item["shape"] != list(state[name].shape):
            raise ValueError("invalid tensor offset or shape")
        raw = bytearray(blob[cursor:cursor + length])
        value = torch.frombuffer(raw, dtype=torch.int8).clone().reshape(item["shape"]).float() * item["scale"]
        state[name] = value
        cursor += length
    if cursor != manifest.get("weights_size", len(blob)):
        raise ValueError("trailing bytes")
    if cfg.tie_embeddings:
        state["lm_head.weight"] = state["embed.weight"]
    model.load_state_dict(state, strict=True)
    return model.eval()


def pack_checkpoint(path: str | Path):
    model, meta, _ = load(Path(path), device="cpu")
    tokenizer_json = None
    if model.cfg.vocab_size != 259:
        candidate = Path(path) / meta.get("tokenizer_file", "")
        if not candidate.is_file():
            candidate = Path(meta.get("tokenizer_path", ""))
        if not candidate.is_file():
            raise FileNotFoundError("checkpoint tokenizer JSON is unavailable")
        tokenizer_json = candidate.read_bytes()
        if meta.get("tokenizer_sha256") and digest(tokenizer_json) != meta["tokenizer_sha256"]:
            raise ValueError("checkpoint tokenizer hash mismatch")
    return pack_model(model, meta.get("generation", "SLAB-GENESIS"), tokenizer_json=tokenizer_json)
