"""Generation registry records stored in immutable devnet SPL Record accounts."""
import hashlib
import json
from pathlib import Path

from packages.genesis.pack import canonical
from packages.genesis.store import publish_record, record_data

PROVIDERS = {"solana-native", "solana-ledger", "arweave", "ipfs", "local-pending"}
GENESIS_ID = "SLAB-GENESIS-TINY"
NATIVE_CHUNK = 8192
RECORD_HEADER = 33


def _checkpoint_dir(path: str | Path) -> Path:
    path = Path(path).expanduser().resolve()
    if (path / "latest.json").exists():
        path = path / json.loads((path / "latest.json").read_text())["path"]
    if not (path / "meta.json").is_file() or not (path / "model.safetensors").is_file():
        raise ValueError("checkpoint must contain meta.json and model.safetensors")
    return path


def build_generation_record(checkpoint_dir: str | Path, rpc) -> dict:
    """Hash exact checkpoint bytes and quote equivalent native account rent with two RPC calls."""
    path = _checkpoint_dir(checkpoint_dir)
    meta = json.loads((path / "meta.json").read_text())
    weights = path / "model.safetensors"
    digest = hashlib.sha256()
    with weights.open("rb") as source:
        while part := source.read(1024 * 1024):
            digest.update(part)
    sha = digest.hexdigest()
    if meta.get("weights_sha256") and meta["weights_sha256"] != sha:
        raise ValueError("checkpoint metadata hash differs from exact weights file")
    size = weights.stat().st_size
    count, remainder = divmod(size, NATIVE_CHUNK)
    full_rent = rpc.rent(NATIVE_CHUNK + RECORD_HEADER) if count else 0
    tail_rent = rpc.rent(remainder + RECORD_HEADER) if remainder else 0
    native_rent = count * full_rent + tail_rent
    run = meta.get("run") or path.parent.name
    step = int(meta["step"])
    record = {"format": "slab-generation-v2", "generation": f"SLAB-{run.upper()}-{step:06d}",
              "parent_generation": GENESIS_ID, "storage_provider": "local-pending",
              "locator": f"local-pending://{run}/{path.name}/model.safetensors",
              "sha256": sha, "weights_bytes": size, "params": int(meta["num_params"]),
              "eval": {key: meta[key] for key in ("val_loss", "train_loss", "tokens_seen") if key in meta},
              "checkpoint_step": step, "model_generation": meta.get("generation"),
              "notes": {"availability": "Weights are local only; upload a copy before public retrieval is possible.",
                        "native_storage_quote": {"cluster": "devnet", "chunk_payload_bytes": NATIVE_CHUNK,
                            "full_chunks": count, "tail_bytes": remainder, "full_chunk_rent_lamports": full_rent,
                            "tail_rent_lamports": tail_rent, "total_lamports": native_rent,
                            "total_sol": native_rent / 1_000_000_000}}}
    return record


def register_generation(checkpoint_dir: str | Path, *, rpc=None, payer=None) -> dict:
    """Promote a real checkpoint into the devnet registry; callable by a future M2 step."""
    from packages.genesis.rpc import RPC
    from packages.genesis.store import load_payer

    rpc = rpc or RPC()
    rpc.check()
    record = build_generation_record(checkpoint_dir, rpc)
    payer = payer or load_payer()
    payload = canonical(record)
    rent = rpc.rent(RECORD_HEADER + len(payload))
    balance = rpc.call("getBalance", str(payer.pubkey()))["value"]
    if balance < rent + 1_000_000:
        raise RuntimeError("insufficient devnet SOL for registry record and fees")
    address, paid, signatures = publish_record(rpc, payer, payload, f"SLAB AI brain {record.get('generation')} | registry record")
    if json.loads(record_data(rpc, address)) != record:
        raise ValueError("published generation record readback mismatch")
    return {"registry_address": address, "record": record, "rent_lamports": paid,
            "transaction_signatures": signatures}


def publish_generation(rpc, payer, generation, provider, locator, sha256, parent=None, label=None):
    if provider not in PROVIDERS:
        raise ValueError("unsupported storage provider")
    if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
        raise ValueError("invalid sha256")
    record = {"format": "slab-generation-v1", "generation": generation,
              "storage_provider": provider, "locator": locator, "sha256": sha256,
              "parent_generation": parent}
    address, rent, signatures = publish_record(rpc, payer, canonical(record),
                                               label or f"SLAB AI brain {generation} | registry record | {provider}")
    return address, record, rent, signatures


def fetch_generation(rpc, address):
    record = json.loads(record_data(rpc, address))
    if record.get("format") not in {"slab-generation-v1", "slab-generation-v2"} or record.get("storage_provider") not in PROVIDERS:
        raise ValueError("invalid generation record")
    return record
