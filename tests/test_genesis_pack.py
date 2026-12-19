import json

import pytest
import torch

from packages.genesis.pack import pack_model, unpack_model
from packages.genesis.fetch import fetch
from packages.genesis.store import RECORD_PROGRAM
from packages.model.slab_model import SlabConfig, SlabModel


def tiny():
    torch.manual_seed(3)
    return SlabModel(SlabConfig(vocab_size=259, dim=16, n_layers=1, n_heads=2, max_seq_len=32))


def test_pack_round_trip_is_bit_exact():
    blob, manifest = pack_model(tiny())
    rebuilt = unpack_model(blob, manifest)
    blob2, manifest2 = pack_model(rebuilt)
    assert blob2 == blob
    assert manifest2 == manifest


def test_tampered_chunk_fails():
    blob, manifest = pack_model(tiny())
    tampered = bytearray(blob)
    tampered[10] ^= 1
    with pytest.raises(ValueError, match="hash"):
        unpack_model(bytes(tampered), manifest)


def test_fetch_rejects_tampered_record():
    blob, manifest = pack_model(tiny())
    records = {}
    for index, meta in enumerate(manifest["chunks"]):
        address = f"chunk-{index}"
        meta["address"] = address
        piece = blob[index * manifest["chunk_size"]:(index + 1) * manifest["chunk_size"]]
        records[address] = piece
    records["manifest"] = json.dumps(manifest).encode()
    damaged = bytearray(records["chunk-0"])
    damaged[0] ^= 1
    records["chunk-0"] = bytes(damaged)

    class FakeRPC:
        def account(self, address):
            return str(RECORD_PROGRAM), b"\x01" + bytes(32) + records[address]

    with pytest.raises(ValueError, match="chunk hash mismatch"):
        fetch(FakeRPC(), "manifest")
