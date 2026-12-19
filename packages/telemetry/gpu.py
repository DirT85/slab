"""Real GPU telemetry via NVML. Returns None fields when a metric is unavailable — never invented values."""
from __future__ import annotations

import threading

_lock = threading.Lock()
_inited = None


def _init() -> bool:
    global _inited
    with _lock:
        if _inited is None:
            try:
                import pynvml
                pynvml.nvmlInit()
                _inited = True
            except Exception:
                _inited = False
    return _inited


def gpu_stats(index: int = 0) -> dict:
    if not _init():
        return {"available": False}
    import pynvml

    out: dict = {"available": True}
    try:
        h = pynvml.nvmlDeviceGetHandleByIndex(index)
    except Exception as e:
        return {"available": False, "error": str(e)}

    def q(key, fn):
        try:
            out[key] = fn()
        except Exception:
            out[key] = None

    q("name", lambda: pynvml.nvmlDeviceGetName(h))
    q("temp_c", lambda: pynvml.nvmlDeviceGetTemperature(h, pynvml.NVML_TEMPERATURE_GPU))
    q("util_pct", lambda: pynvml.nvmlDeviceGetUtilizationRates(h).gpu)
    q("power_w", lambda: pynvml.nvmlDeviceGetPowerUsage(h) / 1000.0)
    q("power_limit_w", lambda: pynvml.nvmlDeviceGetEnforcedPowerLimit(h) / 1000.0)
    mem = None
    try:
        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
    except Exception:
        pass
    out["vram_used_mb"] = mem.used / 2**20 if mem else None
    out["vram_free_mb"] = mem.free / 2**20 if mem else None
    out["vram_total_mb"] = mem.total / 2**20 if mem else None
    q("driver", lambda: pynvml.nvmlSystemGetDriverVersion())
    return out
