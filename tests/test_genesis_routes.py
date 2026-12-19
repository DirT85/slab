import json

from fastapi.testclient import TestClient

from apps.api import genesis_routes
from apps.api.server import APP
from packages.genesis.pack import canonical, pack_model
from packages.genesis.store import RECORD_PROGRAM
from packages.model.slab_model import SlabConfig, SlabModel


def test_generation_list_and_cached_verify(monkeypatch):
    model = SlabModel(SlabConfig(vocab_size=259, dim=16, n_layers=1, n_heads=2, max_seq_len=32))
    blob, manifest = pack_model(model)
    manifest_address = "1" * 32
    registry_address = "2" * 32
    payloads = {}
    for i, item in enumerate(manifest["chunks"]):
        address = str(i + 3) * 32
        item["address"] = address
        payloads[address] = blob[i * manifest["chunk_size"]:(i + 1) * manifest["chunk_size"]]
    payloads[manifest_address] = canonical(manifest)
    payloads[registry_address] = canonical({"format": "slab-generation-v1", "generation": "SLAB-GENESIS",
                                            "storage_provider": "solana-native", "locator": manifest_address,
                                            "sha256": manifest["blob_sha256"], "parent_generation": None})

    class FakeRPC:
        reads = 0

        def account(self, address):
            self.reads += 1
            return str(RECORD_PROGRAM), b"\x01" + bytes(32) + payloads[address]

        def call(self, method, *args):
            if method == "getSignaturesForAddress":
                return [{"blockTime": 1730000000}]
            if method == "getAccountInfo":
                return {"value": {"lamports": 1000}}
            raise AssertionError(method)

    fake = FakeRPC()
    monkeypatch.setattr(genesis_routes, "_rpc", lambda: fake)
    monkeypatch.setattr(genesis_routes, "REGISTRY_ADDRESSES", (registry_address,))
    genesis_routes._verify_cache.clear()
    genesis_routes._generations_cache = None
    client = TestClient(APP)
    listed = client.get("/genesis/generations")
    assert listed.status_code == 200
    assert listed.json()[0]["created"] == 1730000000
    assert listed.json()[0]["locator"] == manifest_address
    reads_after_listing = fake.reads
    assert client.get("/genesis/generations").json() == listed.json()
    assert fake.reads == reads_after_listing
    first = client.get(f"/genesis/verify/{manifest_address}")
    assert first.status_code == 200
    assert first.json()["verified"] is True
    assert first.json()["blob_sha256"] == manifest["blob_sha256"]
    assert first.json()["rent_lamports"] == 1000 * (len(manifest["chunks"]) + 2)
    reads = fake.reads
    second = client.get(f"/genesis/verify/{manifest_address}")
    assert second.json()["cached"] is True
    assert fake.reads == reads
    assert client.get("/genesis/verify/not-an-address").status_code == 400
