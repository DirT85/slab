"""API acceptance tests. Uses the real server module with isolated paths (conftest)."""


def test_health_ok(api_app, monkeypatch):
    """Health runs real functional checks; in the isolated test dir there is no
    checkpoint yet, so that check may fail -- everything else must pass."""
    from apps.api import server
    monkeypatch.setattr(server, "gpu_stats", lambda: {"available": True, "name": "test GPU", "temp_c": 0, "util_pct": 0, "vram_used_mb": 0})
    r = api_app.get("/health")
    assert r.status_code == 200
    d = r.json()
    for name, v in d["checks"].items():
        if name == "checkpoint_load":
            continue
        assert v["ok"], (name, v)


def test_health_checkpoint_check(api_app, checkpoint, monkeypatch):
    from apps.api import server
    monkeypatch.setattr(server, "gpu_stats", lambda: {"available": True, "name": "test GPU", "temp_c": 0, "util_pct": 0, "vram_used_mb": 0})
    r = api_app.get("/health")
    d = r.json()
    assert d["checks"]["checkpoint_load"]["ok"] is True
    assert d["ok"] is True


def test_generate_requires_checkpoint(api_app):
    r = api_app.post("/generate", json={"prompt": "hello", "max_new_tokens": 8})
    assert r.status_code == 503  # no checkpoint yet in the isolated dir


def test_generate_works_after_checkpoint(api_app, checkpoint):
    r = api_app.post("/generate", json={"prompt": "the", "max_new_tokens": 8, "temperature": 1.0})
    assert r.status_code == 200
    d = r.json()
    assert isinstance(d["text"], str) and len(d["text"]) > 0
    assert d["tok_s"] >= 0 and d["ttft_s"] >= 0


def test_train_control_requires_owner_token(api_app):
    assert api_app.post("/train/start", json={"run": "x"}).status_code == 401
    assert api_app.post("/train/stop?run=x").status_code == 401


def test_train_start_with_owner_token(api_app, monkeypatch):
    """Don't actually spawn a trainer: stub Popen and verify the wiring."""
    import apps.api.server as srv

    class FakeProc:
        pid = 424242

    def fake_popen(cmd, **kwargs):
        assert cmd[:3] == [srv.sys.executable, "-m", "apps.trainer.train"]
        return FakeProc()

    monkeypatch.setattr(srv.subprocess, "Popen", fake_popen)
    r = api_app.post("/train/start", json={"run": "testrun", "steps": 2},
                     headers={"authorization": "Bearer test-owner-token"})
    assert r.status_code == 200
    assert r.json()["pid"] == 424242


def test_status_shape(api_app):
    d = api_app.get("/status").json()
    for k in ("runs", "newest_checkpoint", "trainer_pid", "step", "gpu"):
        assert k in d


def test_events_sse_streaming(api_app):
    from packages.telemetry.events import EventStore
    EventStore().emit("SYSTEM", "hello events", {"n": 1})
    with api_app.stream("GET", "/events?after=0") as r:
        assert r.status_code == 200
        chunks = []
        for chunk in r.iter_bytes():
            chunks.append(chunk)
            if b"hello events" in b"".join(chunks):
                break
    body = b"".join(chunks).decode()
    assert "data: " in body and "hello events" in body
