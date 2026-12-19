"""Owner admin login (session cookie) + overview. Password hash lives in ~/.config/slab/admin.json,
never in the repo. The public proxy never forwards /admin, so this is tailnet-only."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import subprocess
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from packages.common import RUN_DIR

router = APIRouter(prefix="/admin", tags=["admin"])
CRED_FILE = Path(os.environ.get("SLAB_ADMIN_FILE", Path.home() / ".config" / "slab" / "admin.json"))
STATIC = Path(__file__).resolve().parents[1] / "web" / "static"
COOKIE = "slab_admin"
SESSION_S = 12 * 3600
PUBLIC_PORT = 8002
_sessions: dict[str, float] = {}
_fails: dict[str, deque] = defaultdict(deque)


def hash_password(password: str, salt: bytes | None = None) -> dict:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return {"salt": salt.hex(), "hash": digest.hex(), "kdf": "scrypt-n14-r8-p1"}


def set_credentials(username: str, password: str, path: Path | None = None):
    path = path or CRED_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"username": username, **hash_password(password)}))
    path.chmod(0o600)


def check_credentials(username: str, password: str, path: Path | None = None) -> bool:
    try:
        rec = json.loads((path or CRED_FILE).read_text())
    except (OSError, ValueError):
        return False
    got = hash_password(password, bytes.fromhex(rec["salt"]))["hash"]
    return hmac.compare_digest(username, rec["username"]) & hmac.compare_digest(got, rec["hash"])


def session_ok(request: Request) -> bool:
    token = request.cookies.get(COOKIE, "")
    exp = _sessions.get(token)
    if exp is None or exp < time.time():
        _sessions.pop(token, None)
        return False
    return True


def require(request: Request):
    if not session_ok(request):
        raise HTTPException(401, "admin login required")


class Login(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


@router.get("")
def page():
    return FileResponse(STATIC / "admin.html")


@router.post("/login")
def login(body: Login, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    q, now = _fails[ip], time.time()
    while q and now - q[0] > 600:
        q.popleft()
    if len(q) >= 5:
        raise HTTPException(429, "too many attempts — wait 10 minutes")
    if not check_credentials(body.username, body.password):
        q.append(now)
        raise HTTPException(401, "wrong username or password")
    token = secrets.token_urlsafe(32)
    _sessions[token] = now + SESSION_S
    response.set_cookie(COOKIE, token, max_age=SESSION_S, httponly=True, samesite="strict", path="/")
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response):
    _sessions.pop(request.cookies.get(COOKIE, ""), None)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request):
    return {"logged_in": session_ok(request)}


def _run(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def funnel_status() -> dict:
    out = _run("tailscale", "funnel", "status")
    on = f"127.0.0.1:{PUBLIC_PORT}" in out and "Funnel on" in out
    url = next((ln.split()[0] for ln in out.splitlines() if ln.startswith("https://") and "Funnel on" in ln), None)
    return {"on": on, "url": url if on else None}


def set_funnel(on: bool) -> dict:
    if on:
        _run("tailscale", "funnel", "--bg", "--https=443", f"http://127.0.0.1:{PUBLIC_PORT}")
    else:
        _run("tailscale", "funnel", "--https=443", "off")
    return funnel_status()


@router.get("/overview")
def overview(request: Request):
    require(request)
    state = {}
    try:
        state = json.loads((RUN_DIR / "autonomy" / "state.json").read_text())
    except (OSError, ValueError):
        pass
    stats = {}
    try:
        stats = json.loads((RUN_DIR / "public" / "stats.json").read_text())
    except (OSError, ValueError):
        pass
    cycles = state.get("cycles") or []
    services = {s: _run("systemctl", "--user", "is-active", s).strip() or "unknown"
                for s in ("slab-dashboard", "slab-telegram", "slab-autonomy", "slab-public")}
    return {"brain": (state.get("accepted") or {}).get("generation"),
            "lessons": {"paused": bool(state.get("paused")), "in_progress": (state.get("in_progress") or {}).get("objective"),
                        "recent": [{"objective": c.get("objective"), "decision": c.get("decision") or c.get("result"),
                                    "reason": c.get("reason")} for c in cycles[-5:]]},
            "public": {"funnel": funnel_status(), "stats": stats}, "services": services}


class FunnelBody(BaseModel):
    on: bool


@router.post("/funnel")
def funnel(body: FunnelBody, request: Request):
    require(request)
    if body.on and _run("systemctl", "--user", "is-active", "slab-public").strip() != "active":
        raise HTTPException(409, "public front door (slab-public) is not running")
    return set_funnel(body.on)
