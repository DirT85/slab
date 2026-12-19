from types import SimpleNamespace

from fastapi.testclient import TestClient

from apps.api import chat_routes, server


def test_chain_question_uses_tool_and_never_calls_model(monkeypatch):
    called = {"model": 0, "chain": 0}
    def answer(question):
        called["chain"] += 1
        assert "tps" in question
        return SimpleNamespace(to_dict=lambda: {"status": "ok", "intent": "network_activity",
                                                "summary": "Measured TPS", "facts": [], "hypotheses": [],
                                                "source": ["solana_rpc"], "limitations": [], "evidence": []})
    async def generate(_):
        called["model"] += 1
        raise AssertionError("model should not run")
    monkeypatch.setattr(chat_routes.chain_ask, "ask", answer)
    monkeypatch.setattr(server, "generate", generate)
    client = TestClient(server.APP)
    result = client.post("/chat", json={"message": "What is Solana tps right now?"})
    assert result.status_code == 200
    assert result.json()["kind"] == "chain_tool"
    assert result.json()["label"] == "SLAB chain tools (not the neural model)"
    assert called == {"model": 0, "chain": 1}


def test_other_message_uses_existing_generator_and_identifies_checkpoint(monkeypatch):
    async def generate(req):
        assert req.prompt == "User: Tell me a story\nSLAB:"
        assert req.stop == "\nUser:"
        return {"text": "Once upon a time\nUser: another", "tok_s": 12.5, "ttft_s": 0.2, "model_step": 1200}
    monkeypatch.setattr(server, "generate", generate)
    monkeypatch.setattr(server, "_gen", SimpleNamespace(meta={"run": "m1", "step": 1200,
        "num_params": 88099584, "weights_sha256": chat_routes.M1_SHA256}))
    result = TestClient(server.APP).post("/chat", json={"message": "Tell me a story"})
    assert result.status_code == 200
    assert result.json()["kind"] == "model"
    assert result.json()["text"] == "Once upon a time"
    assert result.json()["model"]["id"] == "SLAB-M1-001200"
    assert result.json()["model"]["registry_address"] == chat_routes.M1_REGISTRY


def test_unregistered_checkpoint_has_no_registry_link():
    assert chat_routes.model_identity({"run": "m2", "step": 22, "num_params": 100})["registry_link"] is None
