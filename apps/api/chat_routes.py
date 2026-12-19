"""One explicit user question routes to chain tools or SLAB's own local generator."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from packages.chain import ask as chain_ask
from packages.chain import context
from apps.api import chat_memory, wallet
from apps.api.chain_routes import _limit

router = APIRouter(tags=["chat"])
M1_SHA256 = "c6b39496e8585afa7534555b39404b930189926189434223a85d424d1daa173e"
M1_REGISTRY = "C7NUsfYtPak2WztrEW1UYdctf5rUkniX7xtrHZBKuSM4"
SessionID = Annotated[str, Field(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session: SessionID | None = None
    max_new_tokens: int = Field(default=96, ge=1, le=512)
    temperature: float = Field(default=0.8, ge=0, le=2)


def model_identity(meta: dict) -> dict:
    run, step = str(meta.get("run") or "unknown"), int(meta.get("step") or 0)
    registered = run == "m1" and step == 1200 and meta.get("weights_sha256") == M1_SHA256
    registry = M1_REGISTRY if registered else None
    return {"id": f"SLAB-{run.upper()}-{step:06d}", "params": meta.get("num_params"),
            "step": step, "registry_address": registry,
            "registry_link": f"https://explorer.solana.com/address/{registry}?cluster=devnet" if registry else None}


@router.get("/chat/session")
def session_status(session: SessionID, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    state = context.get(session)
    used = 0
    if state.touched:
        tok, _ = chat_memory.window()
        _, used = chat_memory.history(state, tok)
    return {"turns": len(state.turns), "tokens_used": used, "token_budget": chat_memory.TOKEN_BUDGET,
            "expires_at": state.touched + context.TTL if state.touched else None,
            "plan": "free", "wallet": wallet.current(request)}


@router.post("/chat/onchain")
def chat_onchain(body: ChatRequest):
    from apps.api.onchain_chat import answer
    return answer(body)


@router.post("/chat")
async def chat(request: Request, body: ChatRequest):
    question = body.message.strip()
    if not question:
        raise HTTPException(422, "message cannot be blank")
    result = await _answer(request, body, question)
    text = result["answer"]["summary"] if result["kind"] == "chain_tool" else result["text"]
    context.remember(body.session, turn=(question, text))
    from packages.telemetry.chatlog import record
    record("web", body.session, question, text, result.get("label", ""),
           (result.get("source") or {}).get("title") if result["kind"] != "chain_tool" else result["answer"].get("intent"))
    return result


async def _answer(request: Request, body: ChatRequest, question: str):
    from packages.knowledge.retrieve import self_answer
    fact = self_answer(question)
    if fact is not None:  # questions about SLAB itself: answer from SLAB's own fact sheet, word for word
        from apps.api import server
        return {"kind": "model", "label": "SLAB facts (exact)", "text": fact.text.split("\n", 1)[-1].strip(),
                "tok_s": 0, "ttft_s": 0, "model": model_identity(server._gen.meta if server._gen is not None else {}),
                "source": {"title": fact.title, "from": fact.source}}
    intent, _ = chain_ask.classify(question, body.session) if body.session else chain_ask.classify(question)
    if intent != "unknown":
        _limit(request)
        answer = (chain_ask.ask(question, body.session) if body.session else chain_ask.ask(question)).to_dict()
        return {"kind": "chain_tool", "label": "SLAB chain tools (not the neural model)", "answer": answer}
    from apps.api import server

    from packages.inference.tidy import trim_repeats
    from packages.knowledge.retrieve import direct_answer, lookup

    fixed = direct_answer(question)
    if fixed:  # live prices/volume: never let the model invent numbers
        from packages.knowledge.calc import calc
        from packages.knowledge.retrieve import SMALL_TALK_REPLIES
        label = ("SLAB calculator (exact)" if calc(question) else
                 "SLAB (quick reply)" if any(p.fullmatch(question.strip()) for p, _ in SMALL_TALK_REPLIES) else "SLAB (no live data)")
        return {"kind": "model", "label": label, "text": fixed, "tok_s": 0, "ttft_s": 0,
                "model": model_identity(server._gen.meta if server._gen is not None else {}), "source": None}

    state = context.get(body.session)
    if chat_memory.FOLLOW_UP.search(question) and state.turns:
        # "why is it famous?" -> look up with the previous question so "it" means the same thing
        passage = lookup(f"{state.turns[-1][0]} {question}") or lookup(question)
    else:
        passage = lookup(question)  # look it up first, then answer in its own words
    prompt, grounded = chat_memory.build_prompt(context.get(body.session), question, passage, body.max_new_tokens)
    if not grounded:
        passage = None
    temperature = min(body.temperature, 0.5) if passage else body.temperature
    generated = await server.generate(server.GenRequest(prompt=prompt,
                                                       max_new_tokens=body.max_new_tokens,
                                                       temperature=temperature, stop="\nUser:"))
    meta = server._gen.meta if server._gen is not None else {}
    return {"kind": "model", "label": "SLAB neural model", "text": trim_repeats(generated["text"].split("\nUser:", 1)[0]),
            "tok_s": generated["tok_s"], "ttft_s": generated["ttft_s"],
            "model": model_identity(meta),
            "source": {"title": passage.title, "from": passage.source} if passage else None}
