"""OBSERVE guards: unknown idle time must not block; GPU util guards must fire."""
import pytest

from apps.autonomy import idle_minutes, observe
from packages.autonomy.config import DEFAULTS


def test_unknown_idle_returns_none(monkeypatch):
    # loginctl reports IdleSinceHint=0 (Hyprland): we must not guess 0 idle.
    monkeypatch.setattr(
        "apps.autonomy.subprocess.run",
        lambda *a, **k: type("R", (), {"stdout": "IdleSinceHint=0\n", "returncode": 0})()
    )
    assert idle_minutes() is None


def test_observe_skips_idle_gate_when_unknown(monkeypatch):
    cfg = {**DEFAULTS, "max_load_1m": 0, "idle_minutes_required": 2, "max_temp_c": 0,
           "min_free_vram_mb": 0, "max_gpu_util_pct": 100}
    monkeypatch.setattr("apps.autonomy.idle_minutes", lambda: None)
    monkeypatch.setattr("apps.autonomy.gpu_stats", lambda: {})
    r = observe(None, cfg)
    assert r["go"] is True
    assert r["idle_minutes"] is None


def test_observe_blocks_busy_desktop_when_idle_known(monkeypatch):
    cfg = {**DEFAULTS, "max_load_1m": 0, "idle_minutes_required": 2, "max_temp_c": 0,
           "min_free_vram_mb": 0, "max_gpu_util_pct": 100}
    monkeypatch.setattr("apps.autonomy.idle_minutes", lambda: 0.0)
    monkeypatch.setattr("apps.autonomy.gpu_stats", lambda: {})
    r = observe(None, cfg)
    assert r["go"] is False
    assert "desktop active" in r["reason"]


def _gpu(util_pct=None, vram_free_mb=None, temp_c=None):
    return {"util_pct": util_pct, "vram_free_mb": vram_free_mb,
            "vram_used_mb": None, "vram_total_mb": 24000, "temp_c": temp_c}


def test_observe_blocks_high_gpu_util(monkeypatch):
    cfg = {**DEFAULTS, "max_load_1m": 0, "idle_minutes_required": 0, "max_temp_c": 0,
           "min_free_vram_mb": 2048, "max_gpu_util_pct": 30}
    monkeypatch.setattr("apps.autonomy.idle_minutes", lambda: None)
    monkeypatch.setattr("apps.autonomy.torch_cuda_available", lambda: True)
    # plenty of free VRAM, but compute-busy: util guard must fire on its own
    monkeypatch.setattr("apps.autonomy.gpu_stats", lambda: _gpu(util_pct=99.0, vram_free_mb=20000, temp_c=40))
    r = observe(None, cfg)
    assert r["go"] is False
    assert "util" in r["reason"]


def test_observe_blocks_low_vram_when_util_ok(monkeypatch):
    cfg = {**DEFAULTS, "max_load_1m": 0, "idle_minutes_required": 0, "max_temp_c": 0,
           "min_free_vram_mb": 2048, "max_gpu_util_pct": 100}
    monkeypatch.setattr("apps.autonomy.idle_minutes", lambda: None)
    monkeypatch.setattr("apps.autonomy.torch_cuda_available", lambda: True)
    # idle compute but VRAM is nearly exhausted: VRAM guard must fire on its own
    monkeypatch.setattr("apps.autonomy.gpu_stats", lambda: _gpu(util_pct=5.0, vram_free_mb=500, temp_c=40))
    r = observe(None, cfg)
    assert r["go"] is False
    assert "VRAM free" in r["reason"]


def test_observe_allows_idle_gpu(monkeypatch):
    cfg = {**DEFAULTS, "max_load_1m": 0, "idle_minutes_required": 0, "max_temp_c": 0,
           "min_free_vram_mb": 2048, "max_gpu_util_pct": 30}
    monkeypatch.setattr("apps.autonomy.idle_minutes", lambda: None)
    monkeypatch.setattr("apps.autonomy.torch_cuda_available", lambda: True)
    monkeypatch.setattr("apps.autonomy.gpu_stats", lambda: _gpu(util_pct=5.0, vram_free_mb=20000, temp_c=40))
    r = observe(None, cfg)
    assert r["go"] is True
    assert r["reason"] == "ok"