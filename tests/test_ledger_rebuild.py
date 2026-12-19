"""Offline rebuild job, proof isolation and raw on-chain inference tests."""
import json
from types import SimpleNamespace

import pytest

from apps.api import onchain_chat
from apps.public import proxy
from packages import common
from packages.genesis import ledger, rebuild

UID = "abcd1234abcd1234"
SHA = UID + "a" * 48
GEN = "SLAB-WTEST"
UPLOAD = dict(upload_id=UID, blob_sha256=SHA, generation=GEN, piece_count=1000, status="done",
              manifest_address="manifest", registry_address="registry")


@pytest.fixture
def upload(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_RUN_DIR", str(tmp_path))
    monkeypatch.setattr(common, "CKPT_DIR", tmp_path / "checkpoints")
    monkeypatch.setattr(ledger, "RUN", tmp_path / "ledger")
    monkeypatch.setattr(onchain_chat, "_loaded", None)
    monkeypatch.setattr(onchain_chat, "_generator", None)
    ledger.RUN.mkdir()
    path = ledger.RUN / f"{UID}.json"
    path.write_text(json.dumps(UPLOAD))
    monkeypatch.setattr(ledger, "rpc_for", lambda name: "fake" if name == "helius" else pytest.fail("wrong RPC"))
    return path


def verified():
    return dict(status="done", match=True, sha256_expected=SHA, sha256_got=SHA,
                generation=GEN, manifest_address="manifest", finished_at=42)


def test_cli_only_rebuild_and_public_proof(api_app, upload, monkeypatch):
    assert proxy.allowed("GET", "/ledger/rebuild") == "other"
    assert not proxy.allowed("POST", "/ledger/rebuild")
    assert proxy.allowed("POST", "/chat/onchain") == proxy.allowed("POST", "/chat") == "chat"
    assert api_app.get("/ledger/rebuild").json() == {"status": "pending"}
    assert api_app.post("/ledger/rebuild").status_code == 405
    before = upload.read_bytes()
    (ledger.RUN / "rebuild-older.json").write_text(json.dumps(verified()))

    def fetch(address, *, rpc, out, progress):
        assert address == "manifest" and rpc == "fake"
        assert out == common.CKPT_DIR / "onchain" / GEN
        manifest = {**UPLOAD, "first_slot": 34, "last_slot": 56}
        progress(manifest, 500, None)
        proof = api_app.get("/ledger/rebuild").json()
        assert proof["status"] == "running" and proof["pieces_read"] == 500
        assert proof["pieces_per_second"] > 0 and proof["sha256_got"] is None
        progress(manifest, 1000, SHA)

    monkeypatch.setattr(ledger, "fetch", fetch)
    result = rebuild.rebuild()
    assert result == api_app.get("/ledger/rebuild").json()
    assert result["match"] and result["status"] == "done" and result["rpc"] == "helius (devnet)"
    assert result["sha256_expected"] == result["sha256_got"] == SHA
    assert result["pieces_total"] == result["pieces_read"] == 1000
    assert result["first_slot"] == 34 and result["last_slot"] == 56
    assert result["finished_at"] >= result["started_at"] and result["seconds"] >= 0
    assert result["registry_address"] == "registry" and result["manifest_address"] == "manifest"
    assert upload.read_bytes() == before
    assert [u["upload_id"] for u in api_app.get("/ledger/status").json()["uploads"]] == [UID]


def test_incomplete_or_invalid_upload_never_calls_rpc(upload, monkeypatch):
    monkeypatch.setattr(ledger, "rpc_for", lambda *_: pytest.fail("must not spend credits"))
    upload.write_text(json.dumps({**UPLOAD, "status": "publishing"}))
    for uid in (None, UID, "../other"):
        with pytest.raises(rebuild.RebuildError):
            rebuild.rebuild(uid)
    upload.write_text(json.dumps({**UPLOAD, "generation": "../other"}))
    with pytest.raises(ValueError):
        rebuild.rebuild()
    assert rebuild.latest_proof() == {"status": "pending"}


def test_mismatch_records_computed_digest_and_sanitizes_errors(api_app, upload, monkeypatch):
    def failed(address, *, rpc, out, progress):
        progress(UPLOAD, 1000, "b" * 64)
        raise ValueError("private endpoint details")

    monkeypatch.setattr(ledger, "fetch", failed)
    with pytest.raises(rebuild.RebuildError) as exc:
        rebuild.rebuild(UID)
    proof = api_app.get("/ledger/rebuild").json()
    assert proof["status"] == "error" and proof["match"] is False
    assert proof["sha256_got"] == "b" * 64 and proof["finished_at"]
    assert "private endpoint" not in str(proof) + str(exc.value)
    assert api_app.post("/chat/onchain", json={"message": "hi"}).status_code == 503


def test_raw_chat_only_loads_verified_copy_once(api_app, upload, monkeypatch):
    calls, logs = [], []
    monkeypatch.setattr(ledger, "fetch", lambda *_a, **_k: pytest.fail("visitor triggered fetch"))
    monkeypatch.setattr(onchain_chat.chatlog, "record", lambda *args: logs.append(args))
    payload = {"message": "What is SLAB?", "max_new_tokens": 500}
    assert api_app.post("/chat/onchain", json=payload).status_code == 503
    path = rebuild.checkpoint_dir(GEN)
    proof = ledger.RUN / f"rebuild-{UID}.json"
    proof.write_text(json.dumps(verified()))
    assert api_app.post("/chat/onchain", json=payload).status_code == 503
    path.mkdir(parents=True)
    (path / "model.safetensors").touch()
    meta = dict(ledger_blob_sha256=SHA, generation=GEN, ledger_manifest="manifest")
    (path / "meta.json").write_text(json.dumps(meta))
    assert api_app.post("/chat/onchain", json=payload).status_code == 503
    (path / "meta.json").write_text(json.dumps({**meta, "tokenizer_kind": "utf8-bytes-v1"}))

    class TinyGenerator:
        def __init__(self, checkpoint, device):
            assert checkpoint == path and device == "auto-cpu"
            calls.append(checkpoint)

        def sample(self, prompt, max_new_tokens, temperature, stop):
            assert prompt == "User: What is SLAB?\nSLAB:" and max_new_tokens == 80
            return SimpleNamespace(text="Raw answer. Raw answer.\nUser: next")

    monkeypatch.setattr(onchain_chat, "SlabGenerator", TinyGenerator)
    for _ in range(2):
        result = api_app.post("/chat/onchain", json=payload).json()
        assert result["text"] == "Raw answer." and result["label"] == "from the brain rebuilt off Solana"
    assert len(calls) == 1 and len(logs) == 2
    assert logs[0][:4] == ("onchain", None, payload["message"], "Raw answer.")
    proof.write_text(json.dumps({**verified(), "match": False}))
    assert api_app.post("/chat/onchain", json=payload).status_code == 503
    assert api_app.post("/chat/onchain", json={"message": " "}).status_code == 422


def test_byte_pair_checkpoint_rebuild_and_chat(api_app, upload, tokenizer, monkeypatch):
    """Exercise real verification, checkpoint persistence, tokenizer loading and one CPU generation."""
    import time
    import torch
    from packages.model.slab_model import SlabConfig, SlabModel

    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    checkpoint = upload.parent / "source"
    model = SlabModel(SlabConfig(vocab_size=tokenizer.vocab_size, dim=32, n_layers=1, n_heads=2, max_seq_len=64))
    ledger.save(checkpoint, model, extra={"tokenizer_path": str(tokenizer.path)})
    blob, packed = ledger.bundle(checkpoint)
    pieces = ledger.split(blob, 1009)
    manifest = {**UPLOAD, "generation": packed["generation"], "piece_count": len(pieces),
                "blob_size": len(blob), "blob_sha256": ledger.digest(blob), "piece_digest_root": ledger.digest_root(pieces)}
    upload.write_text(json.dumps(manifest))

    def fake_transport(address, *, rpc, out, progress):
        progress(manifest, 0, None)
        return ledger._finish(address, manifest, dict(enumerate(pieces)), ledger.RUN, out, time.monotonic(), progress)

    monkeypatch.setattr(ledger, "fetch", fake_transport)
    proof = rebuild.rebuild()
    assert proof["match"] and proof["sha256_got"] == ledger.digest(blob)
    result = api_app.post("/chat/onchain", json={"message": "Hi", "max_new_tokens": 2, "temperature": 0})
    assert result.status_code == 200 and result.json()["label"] == onchain_chat.LABEL
    gen = onchain_chat._generator
    assert gen.run == rebuild.checkpoint_dir(packed["generation"])
    assert gen.tok.path == gen.run / "tokenizer.json" and gen.device == "cpu"


def test_ledger_cli_helius_and_rebuild_dispatch(upload, monkeypatch, capsys):
    import runpy
    import sys

    monkeypatch.setenv("SLAB_PYTHON", sys.executable)
    cli = runpy.run_path(str(common.ROOT / "scripts" / "slab"))["cmd_ledger"]
    calls = []

    def fetch(address, *, rpc, out, workers):
        calls.append((address, rpc, out))
        return None, {}, None, 1

    def chat(address, prompt, *, rpc, out, tokens):
        calls.append((address, rpc, prompt))
        return "example"

    monkeypatch.setattr(ledger, "fetch", fetch)
    monkeypatch.setattr(ledger, "chat", chat)
    monkeypatch.setattr(rebuild, "rebuild", lambda uid: {"upload_id": uid})
    cli("ledger-fetch", "manifest", "--rpc", "helius", "--out", "brain/")
    cli("ledger-chat", "manifest", "hello", "--rpc", "helius")
    assert calls == [("manifest", "fake", "brain/"), ("manifest", "fake", "hello")]
    cli("ledger-rebuild", "--upload-id", UID)
    assert UID in capsys.readouterr().out
