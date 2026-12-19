import time

from fastapi.testclient import TestClient

from apps.api import admin
from apps.public import proxy


def test_allowlist_keeps_controls_private():
    ok = [("GET", "/"), ("GET", "/static/chat.html"), ("GET", "/static/onchain.js"), ("POST", "/chat"),
          ("GET", "/static/explore.html"), ("GET", "/static/learning.html"), ("GET", "/learning"), ("GET", "/static/forensics.html"), ("GET", "/static/chain.html"),
          ("GET", "/chain/token/So11111111111111111111111111111111111111112"), ("GET", "/ledger/status")]
    no = [("POST", "/train/start"), ("POST", "/train/stop"), ("POST", "/autonomy/pause"), ("POST", "/generate"),
          ("GET", "/admin"), ("POST", "/admin/login"), ("GET", "/events"), ("GET", "/history"),
          ("GET", "/chain/credits/owner"), ("GET", "/static/index.html"), ("GET", "/static/admin.html"),
          ("GET", "/docs"), ("GET", "/openapi.json"), ("DELETE", "/chat"),
          ("GET", "/static/../server.py")]
    assert all(proxy.allowed(m, p) for m, p in ok)
    assert not any(proxy.allowed(m, p) for m, p in no)


def test_rate_limit_per_visitor_and_global(monkeypatch):
    proxy._hits.clear(); proxy._daily.clear()
    now = time.monotonic()
    assert all(proxy._take("chat", "a", now) for _ in range(6))
    assert not proxy._take("chat", "a", now)
    assert proxy._take("chat", "a", now + 61)  # window slides
    for i in range(30):
        proxy._take("chat", f"v{i}", now + 62)
    assert not proxy._take("chat", "fresh", now + 62)  # everyone together is capped too


def test_proxy_blocks_without_calling_upstream(monkeypatch):
    called = []
    monkeypatch.setattr(proxy, "_forward", lambda *a: called.append(a))
    r = TestClient(proxy.app).post("/train/start", json={})
    assert r.status_code == 404 and not called


def test_admin_login_session_and_throttle(tmp_path, monkeypatch):
    cred = tmp_path / "admin.json"
    monkeypatch.setattr(admin, "CRED_FILE", cred)
    admin.set_credentials("admin", "pw-test", cred)
    assert "pw-test" not in cred.read_text() and oct(cred.stat().st_mode)[-3:] == "600"
    from fastapi import FastAPI
    app = FastAPI(); app.include_router(admin.router)
    c = TestClient(app)
    assert c.get("/admin/overview").status_code == 401
    assert c.post("/admin/login", json={"username": "admin", "password": "nope"}).status_code == 401
    assert c.post("/admin/login", json={"username": "admin", "password": "pw-test"}).status_code == 200
    assert c.get("/admin/me").json() == {"logged_in": True}
    c.post("/admin/logout")
    assert c.get("/admin/me").json() == {"logged_in": False}
    admin._fails.clear()
    for _ in range(5):
        c.post("/admin/login", json={"username": "admin", "password": "x"})
    assert c.post("/admin/login", json={"username": "admin", "password": "pw-test"}).status_code == 429
    admin._fails.clear()
