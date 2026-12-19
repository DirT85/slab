from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from apps.api import chat_memory, chat_routes, server
from packages.chain import context
from packages.knowledge import retrieve

SID = "memory-test-session"


def test_recent_twenty_expire_together():
    context.remember(SID, mint="mint", now=100)
    for i in range(25):
        context.remember(SID, turn=(str(i), "a" * 1000), now=101 + i)
    saved = context.get(SID, now=125 + context.TTL - 1)
    assert saved.mint == "mint"
    assert [q for q, _ in saved.turns] == [str(i) for i in range(5, 25)]
    assert len(saved.turns[-1][1]) == 320
    assert context.get(SID, now=125 + context.TTL) == context.Subject()


def test_whole_prompt_stays_within_both_budgets(tokenizer, monkeypatch):
    state = context.Subject(mint="mint", turns=tuple((f"q{i}", "🦀" * 5) for i in range(20)))
    for limit in (96, 256, 1024):
        monkeypatch.setattr(chat_memory, "window", lambda: (tokenizer, limit))
        for question in ("why?", "why " + "é" * 19, "why " + "x" * 508):
            current = retrieve.grounded_prompt(question, None)
            if len(tokenizer.encode(current, bos=True)) + 32 > limit:
                with pytest.raises(HTTPException, match="too long"):
                    chat_memory.build_prompt(state, question, None, 32)
                continue
            prompt, _ = chat_memory.build_prompt(state, question, None, 32)
            assert prompt.endswith(current)
            assert len(tokenizer.encode(prompt.removesuffix(current))) <= 300
            assert len(tokenizer.encode(prompt, bos=True)) + 32 <= limit
    assert "mint: mint" in prompt and "User: q0\n" not in prompt
    assert prompt.index("User: q18") < prompt.index("User: q19")
    state.turns = (("x" * 2000, "z"),)
    assert "User: x" not in chat_memory.history(state, tokenizer)[0]


def test_session_uses_chain_and_neural_history(api_app, monkeypatch, tokenizer):
    monkeypatch.setattr(context, "_subjects", {})
    monkeypatch.setattr(chat_memory, "window", lambda: (tokenizer, 1024))
    monkeypatch.setattr(retrieve, "lookup", lambda q: None)
    monkeypatch.setattr(retrieve, "direct_answer", lambda q: None)
    monkeypatch.setattr(chat_routes.chain_ask, "classify", lambda q, s: ("tps" if q == "tps" else "unknown", None))
    monkeypatch.setattr(chat_routes.chain_ask, "ask", lambda q, s: SimpleNamespace(to_dict=lambda: {"summary": "tool result"}))
    prompts = []

    async def generate(req):
        prompts.append(req.prompt)
        return {"text": "model result", "tok_s": 1, "ttft_s": 1}

    monkeypatch.setattr(server, "generate", generate)
    for message in ("tps", "first", "why is that?"):
        assert api_app.post("/chat", json={"session": SID, "message": message}).is_success
    assert prompts[-2] == "User: first\nSLAB:"  # a fresh question never sees old turns (small models copy them)
    assert prompts[-1] == "User: tps\nSLAB: tool result\nUser: first\nSLAB: model result\nUser: why is that?\nSLAB:"
    route = f"/chat/session?session={SID}"
    status = api_app.get(route).json()
    assert status["turns"] == 3 and status["plan"] == "free" and status["wallet"] is None
    assert 0 < status["tokens_used"] <= status["token_budget"] == 300
    assert api_app.get(route).json()["expires_at"] == status["expires_at"]
    assert api_app.get(route + "other").json()["turns"] == 0
    context._subjects[SID].touched -= context.TTL
    assert api_app.get(route).json()["tokens_used"] == 0
