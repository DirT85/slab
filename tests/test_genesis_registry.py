import hashlib
import json

import pytest

from packages.genesis.registry import build_generation_record, fetch_generation, register_generation


class FakeRPC:
    def __init__(self):
        self.quoted = []

    def check(self):
        pass

    def rent(self, size):
        self.quoted.append(size)
        return size * 10

    def call(self, method, *args):
        assert method == "getBalance"
        return {"value": 10_000_000}


def checkpoint(tmp_path, weights=b"abc"):
    run = tmp_path / "m1"
    step = run / "step_001200"
    step.mkdir(parents=True)
    (step / "model.safetensors").write_bytes(weights)
    (step / "meta.json").write_text(json.dumps({"run": "m1", "step": 1200, "num_params": 88,
                                                 "weights_sha256": hashlib.sha256(weights).hexdigest(),
                                                 "val_loss": 2.1, "tokens_seen": 100}))
    (run / "latest.json").write_text(json.dumps({"path": step.name}))
    return run


def test_build_record_hashes_exact_weights_and_quotes_native_rent(tmp_path):
    run = checkpoint(tmp_path, b"a" * 9000)
    rpc = FakeRPC()
    record = build_generation_record(run, rpc)
    assert record["generation"] == "SLAB-M1-001200"
    assert record["parent_generation"] == "SLAB-GENESIS-TINY"
    assert record["sha256"] == hashlib.sha256(b"a" * 9000).hexdigest()
    assert record["params"] == 88 and record["eval"]["val_loss"] == 2.1
    assert record["storage_provider"] == "local-pending"
    assert rpc.quoted == [8192 + 33, 808 + 33]
    assert record["notes"]["native_storage_quote"]["total_lamports"] == (8192 + 33 + 808 + 33) * 10
    (run / "step_001200" / "model.safetensors").write_bytes(b"changed")
    with pytest.raises(ValueError, match="hash differs"):
        build_generation_record(run, FakeRPC())


def test_register_generation_uses_devnet_record_writer(tmp_path, monkeypatch):
    run = checkpoint(tmp_path)
    rpc = FakeRPC()
    class Payer:
        def pubkey(self):
            return "payer"
    seen = {}
    def publish(_rpc, _payer, payload, label=None):
        seen["payload"] = payload
        seen["label"] = label
        return "registry-address", 100, ["signature"]
    monkeypatch.setattr("packages.genesis.store.publish_record", publish)
    monkeypatch.setattr("packages.genesis.registry.publish_record", publish)
    monkeypatch.setattr("packages.genesis.registry.record_data", lambda _rpc, _address: seen["payload"])
    result = register_generation(run, rpc=rpc, payer=Payer())
    assert result["registry_address"] == "registry-address"
    assert result["transaction_signatures"] == ["signature"]
    assert fetch_generation(rpc, "registry-address") == result["record"]


def test_memo_label_is_readable_and_capped():
    from packages.genesis.store import MEMO_PROGRAM, memo
    ix = memo("SLAB AI brain SLAB-CHAT-SFT3 | registry record")
    assert ix.program_id == MEMO_PROGRAM and bytes(ix.data).startswith(b"SLAB AI brain")
    import pytest
    with pytest.raises(ValueError):
        memo("x" * 301)
