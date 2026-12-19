"""Bounded, expiring conversation state. Chat text stays in RAM."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

TTL = 30 * 60
MAX_SESSIONS = 2048
MAX_TURNS = 20


@dataclass
class Subject:
    mint: str | None = None
    wallet: str | None = None
    holders: list[dict] = field(default_factory=list)
    touched: float = 0
    turns: tuple[tuple[str, str], ...] = ()


_lock = threading.RLock()
_subjects: dict[str, Subject] = {}


def get(session: str | None, now: float | None = None) -> Subject:
    if not session:
        return Subject()
    now = time.time() if now is None else now
    with _lock:
        item = _subjects.get(session)
        if item and now - item.touched < TTL:
            return Subject(item.mint, item.wallet, list(item.holders), item.touched, item.turns)
        _subjects.pop(session, None)
    return Subject()


def remember(session: str | None, *, mint: str | None = None, wallet: str | None = None,
             holders: list[dict] | None = None, turn: tuple[str, str] | None = None,
             now: float | None = None) -> None:
    if not session:
        return
    now = time.time() if now is None else now
    with _lock:
        for key, value in list(_subjects.items()):
            if now - value.touched >= TTL:
                del _subjects[key]
        item = _subjects.get(session, Subject())
        if mint and mint != item.mint:
            item.holders = []
        if mint:
            item.mint = mint
        if wallet:
            item.wallet = wallet
        if holders is not None:
            item.holders = list(holders[:20])
        if turn is not None:
            question, answer = turn
            item.turns = (*item.turns, (question, answer[:320]))[-MAX_TURNS:]
        item.touched = now
        _subjects[session] = item
        while len(_subjects) > MAX_SESSIONS:
            del _subjects[min(_subjects, key=lambda key: _subjects[key].touched)]
