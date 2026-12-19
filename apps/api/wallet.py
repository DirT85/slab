"""Message-only wallet login. Challenges and opaque sessions live in this process."""
from __future__ import annotations

import base64
import secrets
import threading
import time
from collections import deque

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from solders.pubkey import Pubkey
from solders.signature import Signature

router = APIRouter(prefix="/auth", tags=["wallet"])
COOKIE = "slab_wallet"
NONCE_TTL = 300
SESSION_TTL = 12 * 3600
_lock = threading.Lock()
_nonces: dict[str, int] = {}
_sessions: dict[str, tuple[str, float]] = {}
_hits: deque[tuple[float, str]] = deque()


def _limit(request: Request, now: float):
    ip = request.client.host if request.client else "?"
    while _hits and _hits[0][0] <= now - 60:
        _hits.popleft()
    if len(_hits) >= 240 or sum(host == ip for _, host in _hits) >= 30:
        raise HTTPException(429, "Too many wallet requests. Try again in a minute.")
    _hits.append((now, ip))
    for nonce, issued in list(_nonces.items()):
        if issued + NONCE_TTL <= now:
            del _nonces[nonce]
    for token, (_, expires) in list(_sessions.items()):
        if expires <= now:
            del _sessions[token]


def current(request: Request) -> str | None:
    token = request.cookies.get(COOKIE)
    with _lock:
        entry = _sessions.get(token)
        return entry[0] if entry and time.time() < entry[1] else None


def _message(nonce: str, issued: int) -> bytes:
    return f"SLAB login\nnonce: {nonce}\nissued: {issued}".encode()


@router.get("/nonce")
def challenge(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with _lock:
        now = time.time()
        _limit(request, now)
        nonce = secrets.token_urlsafe(32)
        _nonces[nonce] = issued = int(now)
    return {"nonce": nonce, "issued": issued}


class Login(BaseModel):
    pubkey: str = Field(max_length=44)
    nonce: str = Field(max_length=64)
    signature: str = Field(max_length=88)


@router.post("/wallet")
def login(body: Login, request: Request, response: Response):
    with _lock:
        _limit(request, time.time())
        # Consume before verification so simultaneous requests cannot replay a challenge.
        issued = _nonces.pop(body.nonce, None)
    if issued is None:
        raise HTTPException(401, "Invalid or expired nonce")
    try:
        key = Pubkey.from_string(body.pubkey)
        if body.signature.endswith("=="):
            signature = Signature.from_bytes(base64.b64decode(body.signature, validate=True))
        else:
            signature = Signature.from_string(body.signature)
        valid = signature.verify(key, _message(body.nonce, issued))
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(401, "Invalid wallet signature")
    token = secrets.token_urlsafe(32)
    with _lock:
        _sessions.pop(request.cookies.get(COOKIE), None)
        _sessions[token] = (body.pubkey, time.time() + SESSION_TTL)
    response.set_cookie(COOKIE, token, max_age=SESSION_TTL, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https")
    return {"wallet": body.pubkey}


@router.post("/logout")
def logout(request: Request, response: Response):
    with _lock:
        _sessions.pop(request.cookies.get(COOKIE), None)
    response.delete_cookie(COOKIE, httponly=True, samesite="strict")
    return {"ok": True}
