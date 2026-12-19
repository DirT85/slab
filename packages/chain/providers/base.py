"""What every data provider must declare (amendment §6), plus a shared HTTP helper."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field

import requests

from ..budget import ProviderBudget

UA = "SLAB-chain/0.1 (+read-only research)"


@dataclass
class Declaration:
    name: str
    kind: str  # "rpc" | "analytics" | "local"
    methods: list[str]
    historical_coverage: str
    pricing: str
    request_limits: str
    monthly_limits: str
    freshness: str
    license: str
    auth: str
    enabled: bool = True
    notes: str = ""


@dataclass
class Health:
    ok: bool | None = None  # None = not checked yet
    checked_at: float = 0
    latency_ms: int | None = None
    error: str = ""
    consecutive_failures: int = 0


class UpstreamError(Exception):
    pass


class Provider:
    declaration: Declaration
    budget: ProviderBudget

    def __init__(self):
        self.health = Health()
        self.session = requests.Session()
        self.session.headers["User-Agent"] = UA

    def supports(self, method: str) -> bool:
        return self.declaration.enabled and method in self.declaration.methods

    def _record(self, ok: bool, t0: float, err: str = "") -> None:
        h = self.health
        h.ok, h.checked_at, h.latency_ms, h.error = ok, time.time(), int((time.time() - t0) * 1000), err[:200]
        h.consecutive_failures = 0 if ok else h.consecutive_failures + 1

    def http(self, method: str, url: str, *, credits: float = 0, retries: int = 1, **kw) -> requests.Response:
        """Budgeted request with bounded retries and backoff. Never retries past the quota."""
        delay = 1.0
        for attempt in range(retries + 1):
            self.budget.spend(method, credits)
            t0 = time.time()
            try:
                r = self.session.request("POST" if "json" in kw else "GET", url, timeout=20, **kw)
            except requests.RequestException as e:
                self._record(False, t0, str(e))
                if attempt == retries:
                    raise UpstreamError(f"{self.declaration.name}: {e}") from e
            else:
                if r.status_code == 429 or r.status_code >= 500:
                    self._record(False, t0, f"HTTP {r.status_code}")
                    if attempt == retries:
                        raise UpstreamError(f"{self.declaration.name}: HTTP {r.status_code}")
                    ra = r.headers.get("Retry-After")
                    delay = max(delay, float(ra)) if ra and ra.isdigit() else delay
                else:
                    self._record(r.ok, t0, "" if r.ok else f"HTTP {r.status_code}")
                    if not r.ok:
                        raise UpstreamError(f"{self.declaration.name}: HTTP {r.status_code}: {r.text[:200]}")
                    return r
            time.sleep(min(delay, 10))
            delay *= 2
        raise UpstreamError("unreachable")

    def status(self) -> dict:
        return {"declaration": asdict(self.declaration), "health": asdict(self.health),
                "usage_today": self.budget.remaining()}
