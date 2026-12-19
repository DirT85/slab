"""Build a bounded transcript in the serving model's User/SLAB format."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException

from packages.chain.context import Subject
from packages.knowledge.retrieve import grounded_prompt
from packages.model.checkpoint import serving_checkpoint
from packages.model.tokenizer_loader import tokenizer_from_checkpoint

TOKEN_BUDGET = 300
PROMPT_CHARS = 2200  # GenRequest limit


@lru_cache(maxsize=1)
def _window(path: Path):
    meta = json.loads((path / "meta.json").read_text())
    return tokenizer_from_checkpoint(path), meta["config"]["max_seq_len"]


def window():
    # Chain-only conversations can precede the first model load.
    from apps.api import server

    path = serving_checkpoint(server.CKPT_DIR)
    gen = server._gen
    if gen is not None and hasattr(gen, "tok") and (path is None or gen.run == path):
        return gen.tok, gen.cfg.max_seq_len
    if path is not None:
        return _window(path)
    return None, 1024


def _count(tok, text: str) -> int:
    # Byte-level BPE cannot use more tokens than UTF-8 bytes without BOS.
    return len(tok.encode(text)) if tok is not None else len(text.encode())


def history(state: Subject, tok, prompt: str = "", room: int = TOKEN_BUDGET) -> tuple[str, int]:
    """Keep the latest complete turns, counting delimiters and checking the joined prompt."""
    fields = [f"{key}: {value}" for key, value in (("mint", state.mint), ("wallet", state.wallet)) if value]
    prefix = "Subject: " + ", ".join(fields) + "\n" if fields else ""

    def fits(text):
        return (len(text + prompt) <= PROMPT_CHARS and _count(tok, text) <= TOKEN_BUDGET
                and _count(tok, text + prompt) <= room)

    if not fits(prefix):
        prefix = ""
    turns = ""
    for question, answer in reversed(state.turns):
        # Keep role delimiters in user-provided text from introducing extra turns.
        q = " ".join(question.split())
        a = " ".join(answer.split())
        candidate = f"User: {q}\nSLAB: {a}\n" + turns
        if not fits(prefix + candidate):
            break
        turns = candidate
    return prefix + turns, _count(tok, prefix + turns)


FOLLOW_UP = re.compile(r"\b(?:it|its|it's|that|this|those|these|they|them|their|he|she|him|her|his|"
                       r"more|else|again|also|why|explain|elaborate|continue|go on|same|above|previous|earlier)\b", re.I)


def build_prompt(state: Subject, question: str, passage, output_tokens: int) -> tuple[str, bool]:
    tok, limit = window()
    room = limit - output_tokens - 1  # reserve BOS and the requested reply
    current = grounded_prompt(question, passage)
    if len(current) > PROMPT_CHARS or _count(tok, current) > room:
        passage = None
        current = grounded_prompt(question, None)
    if _count(tok, current) > room:
        raise HTTPException(422, "Question too long for this model. Shorten it or request a shorter reply.")
    # A small model copies whatever transcript it is shown: past turns only go in for real
    # follow-ups ("why?", "tell me more about it"), never in front of a fresh question.
    prefix = history(state, tok, current, room)[0] if FOLLOW_UP.search(question) else ""
    return prefix + current, passage is not None
