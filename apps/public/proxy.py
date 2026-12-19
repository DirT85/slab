"""Allowlist + rate-limit reverse proxy in front of the private SLAB API.

Listens on 127.0.0.1 only; Tailscale Funnel points here. Training/admin controls, telemetry and
the owner's Helius credit page are never reachable from outside. Stdlib HTTP only (no new deps).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
import urllib.error
import urllib.request
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

UPSTREAM = os.environ.get("SLAB_UPSTREAM", "http://127.0.0.1:8001")
STATS = Path(os.environ.get("SLAB_RUN_DIR", Path(__file__).resolve().parents[2] / "run")) / "public" / "stats.json"
MAX_BODY = 8 * 1024

PUBLIC_PAGES = {"chat.html", "chain.html", "explore.html", "learning.html", "forensics.html", "bubble.html", "onchain.html", "genesis.html"}
PRIVATE_STATIC = {"index.html", "admin.html", "admin.js"}
GET_EXACT = {"/", "/health", "/ledger/status", "/ledger/rebuild", "/learning"}
GET_PREFIX = ("/static/", "/chain/", "/genesis/")
GET_BLOCK = {"/chain/credits/owner"}
POST_EXACT = {"/chat", "/chat/onchain"}
WALLET_POST = {"/auth/wallet", "/auth/logout"}
WALLET_COOKIE = "slab_wallet"

# (per-visitor per minute, all visitors per minute)
LIMITS = {"chat": (6, 30), "chain": (20, 120), "other": (240, 3000),
          "auth": (12, 120), "memory": (30, 300)}
DAILY_CHAT_PER_VISITOR = 100

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_hits: dict[tuple[str, str], deque] = defaultdict(deque)
_daily: dict[str, tuple[str, int]] = {}
_stats = {"started_at": time.time(), "allowed": 0, "blocked": 0, "rate_limited": 0, "by_kind": {}}


def allowed(method: str, path: str) -> str | None:
    """The limit bucket for an allowed request, or None if it must not leave the house."""
    if ".." in path or "//" in path:
        return None
    if method == "POST":
        if path in WALLET_POST:
            return "auth"
        return "chat" if path in POST_EXACT else None
    if method == "GET" and path == "/auth/nonce":
        return "auth"
    if method == "GET" and path in ("/chat/session", "/plans"):
        return "memory"
    if method not in ("GET", "HEAD"):
        return None
    if path in GET_BLOCK:
        return None
    if path.startswith("/static/"):
        name = path.rsplit("/", 1)[-1]
        if name in PRIVATE_STATIC or (name.endswith(".html") and name not in PUBLIC_PAGES):
            return None
        return "other"
    if path.startswith(("/chain/", "/genesis/")):
        return "chain"
    return "other" if path in GET_EXACT else None


def visitor(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "unknown")


def _take(kind: str, who: str, now: float) -> bool:
    per, total = LIMITS[kind]
    for key, cap in (((kind, who), per), ((kind, "*"), total)):
        q = _hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= cap:
            return False
    if kind == "chat":
        day = time.strftime("%Y-%m-%d")
        d, n = _daily.get(who, (day, 0))
        n = n if d == day else 0
        if n >= DAILY_CHAT_PER_VISITOR:
            return False
        _daily[who] = (day, n + 1)
    _hits[(kind, who)].append(now)
    _hits[(kind, "*")].append(now)
    return True


def _save_stats():
    try:
        STATS.parent.mkdir(parents=True, exist_ok=True)
        STATS.write_text(json.dumps({**_stats, "updated_at": time.time()}))
    except OSError:
        pass


def _count(field: str, kind: str | None = None):
    _stats[field] += 1
    if kind:
        _stats["by_kind"][kind] = _stats["by_kind"].get(kind, 0) + 1
    _save_stats()


SAFE_HEADERS = {"content-type", "cache-control", "etag", "last-modified"}
SECURITY = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY", "Permissions-Policy": "camera=(), microphone=(), geolocation=()"}


def _forward(method: str, url: str, body: bytes | None, ctype: str | None, token: str | None):
    req = urllib.request.Request(url, data=body, method=method)
    if token and re.fullmatch(r"[\w-]{43}", token, re.ASCII):
        req.add_header("Cookie", f"{WALLET_COOKIE}={token}")
    if ctype:
        req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            headers = {k: v for k, v in r.headers.items() if k.lower() in SAFE_HEADERS}
            cookie = r.headers.get("Set-Cookie", "")
            if method == "POST" and req.selector.split("?")[0] in WALLET_POST and cookie.startswith(WALLET_COOKIE + "="):
                headers["Set-Cookie"] = cookie + "; Secure"  # Funnel terminates HTTPS
            return r.status, headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k: v for k, v in e.headers.items() if k.lower() in SAFE_HEADERS}, e.read()


@app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
async def gate(path: str, request: Request):
    path = "/" + path
    kind = allowed(request.method, path)
    if kind is None:
        _count("blocked")
        return JSONResponse({"error": "not available on the public site"}, 404, headers=SECURITY)
    if not _take(kind, visitor(request), time.monotonic()):
        _count("rate_limited", kind)
        return JSONResponse({"error": "slow down a little — try again in a minute"}, 429,
                            headers={**SECURITY, "Retry-After": "60"})
    body = None
    if request.method == "POST":
        body = await request.body()
        if len(body) > MAX_BODY:
            _count("blocked")
            return JSONResponse({"error": "message too long"}, 413, headers=SECURITY)
    q = ("?" + re.sub(r"[^\w\-.=&%+,:]", "", request.url.query)) if request.url.query else ""
    token = request.cookies.get(WALLET_COOKIE) if path in WALLET_POST or path == "/chat/session" else None
    try:
        status, headers, content = await asyncio.to_thread(
            _forward, request.method, UPSTREAM + path + q, body, request.headers.get("content-type"), token)
    except (urllib.error.URLError, TimeoutError):
        return JSONResponse({"error": "SLAB is offline right now"}, 503, headers=SECURITY)
    _count("allowed", kind)
    return Response(content, status, headers={**headers, **SECURITY})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("SLAB_PUBLIC_PORT", "8002")), log_level="warning")
