import base64
import json
from collections import defaultdict, deque
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from solders.keypair import Keypair

from apps.api import admin, plans, wallet
from apps.public import proxy

SESSION = "/chat/session?session=browser-test-session"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(wallet, "_hits", deque())
    monkeypatch.setattr(wallet, "_nonces", {})
    monkeypatch.setattr(wallet, "_sessions", {})
    monkeypatch.setattr(plans, "CONFIG", tmp_path)
    monkeypatch.setattr(proxy, "_hits", defaultdict(deque))
    monkeypatch.setattr(proxy, "STATS", tmp_path / "stats.json")


def signed(client):
    key = Keypair()
    data = client.get("/auth/nonce").json()
    message = f"SLAB login\nnonce: {data['nonce']}\nissued: {data['issued']}".encode()
    return {"pubkey": str(key.pubkey()), "nonce": data["nonce"], "signature": str(key.sign_message(message))}


def test_verify_replay_and_logout(api_app):
    body = signed(api_app)
    response = api_app.post("/auth/wallet", json=body)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert api_app.post("/auth/wallet", json=body).status_code == 401
    assert api_app.get(SESSION).json()["wallet"] == body["pubkey"]
    assert api_app.get("/admin/plans").status_code == 401
    token = api_app.cookies[wallet.COOKIE]
    assert api_app.post("/auth/logout").is_success
    assert token not in wallet._sessions
    assert api_app.get(SESSION).json()["wallet"] is None


def test_bad_signature_and_expiry(api_app, monkeypatch):
    body = signed(api_app)
    assert api_app.post("/auth/wallet", json={**body, "pubkey": str(Keypair().pubkey())}).status_code == 401
    assert api_app.post("/auth/wallet", json=body).status_code == 401
    assert api_app.post("/auth/wallet", json={**signed(api_app), "signature": "bad"}).status_code == 401
    body = signed(api_app)
    now = wallet._nonces[body["nonce"]] + 300
    monkeypatch.setattr(wallet, "time", SimpleNamespace(time=lambda: now))
    assert api_app.post("/auth/wallet", json=body).status_code == 401
    assert api_app.get(SESSION).json()["wallet"] is None


def test_wallet_limits(api_app):
    for _ in range(30):
        assert api_app.get("/auth/nonce").is_success
    assert api_app.get("/auth/nonce").status_code == 429
    assert api_app.post("/auth/wallet", json={"nonce": "", "pubkey": "", "signature": ""}).status_code == 429


def test_plans_defaults_authorization_validation(api_app, tmp_path, monkeypatch):
    address = Keypair().pubkey()
    (tmp_path / "devnet-keypair.json").write_text(json.dumps([0] * 32 + list(bytes(address))))
    data = api_app.get("/plans").json()
    assert data["network"] == "devnet" and data["pay_to"] == str(address)
    assert [(p["sol"], p["seconds"]) for p in data["plans"]] == [(0.05, 86400), (0.25, 2592000), (1, None)]
    path = tmp_path / "plans.json"
    assert json.loads(path.read_text()) == data
    payload = {"plans": [{k: p[k] for k in ("id", "label", "sol")} for p in data["plans"]]}
    assert api_app.post("/admin/plans", json=payload).status_code == 401
    monkeypatch.setattr(admin, "_sessions", {"owner": float("inf")})
    api_app.cookies.set(admin.COOKIE, "owner")
    day = payload["plans"][0]
    for price in (0, -1, 100.001, True, "NaN"):
        day["sol"] = price
        assert api_app.post("/admin/plans", json=payload).status_code == 422
    day.update(label="Day pass", enabled=False, sol=100)
    assert api_app.post("/admin/plans", json={**payload, "network": "other"}).status_code == 422
    assert api_app.post("/admin/plans", json=payload).is_success
    assert len(api_app.get("/plans").json()["plans"]) == 2
    assert api_app.get("/admin/plans").json()["plans"][0] == dict(day, seconds=86400)
    path.write_text(json.dumps({**data, "network": "other"}))
    assert api_app.get("/plans").status_code == 503


def test_proxy_wallet_cookie_and_allowlist(api_app, monkeypatch):
    assert proxy.allowed("GET", "/plans") == "memory"
    for path in ("/admin/plans", "/admin/login", "/auth/other", "/auth/../admin", "/plans/edit"):
        assert not any(proxy.allowed(method, path) for method in ("POST", "GET"))
    assert not proxy.allowed("POST", "/plans") and not proxy.allowed("GET", "/auth/logout")

    def upstream(req, timeout):
        assert "slab_admin" not in req.get_header("Cookie", "")
        api_app.cookies.clear()
        response = api_app.request(req.method, req.selector, content=req.data, headers=dict(req.header_items()))
        response.raise_for_status()
        response.status = response.status_code
        return response

    from contextlib import nullcontext
    monkeypatch.setattr(proxy.urllib.request, "urlopen", lambda *a, **kw: nullcontext(upstream(*a, **kw)))
    c = TestClient(proxy.app, base_url="https://testserver")
    c.cookies.set(admin.COOKIE, "private")
    body = signed(c)
    from solders.signature import Signature
    body["signature"] = base64.b64encode(bytes(Signature.from_string(body["signature"]))).decode()
    result = c.post("/auth/wallet", json=body)
    assert "secure" in result.headers["set-cookie"].lower()
    assert c.get(SESSION).json()["wallet"] == body["pubkey"]
    assert c.post("/auth/logout").is_success
    assert c.get(SESSION).json()["wallet"] is None
    assert not wallet._sessions
