"""Pick a provider by capability, health and remaining quota; fall through on failure.

Order: opted-in providers the owner configured, then the free public RPC. A provider with
3+ consecutive failures is skipped for 60 s. If nobody can serve, raise -> the caller reports
"unavailable" honestly.
"""
from __future__ import annotations

import hashlib
import json
import time
import zlib
from contextlib import contextmanager
from contextvars import ContextVar

from . import cache, store
from .budget import QuotaExceeded
from .providers.base import UpstreamError
from .providers.helius_optional import HeliusOptional, opted_in
from .providers.public_analytics import DefiLlama
from .providers.public_market import DexScreener
from .providers.solana_rpc import SolanaRPC


# Methods the official public RPC refuses outright: go straight to an opted-in provider for these.
PUBLIC_DISABLED = {"getTokenLargestAccounts", "getAsset", "getAssetBatch"}
OPT_IN_PROVIDERS = {"helius_optional"}
RPC_TTLS = {"getAccountInfo": 60, "getBalance": 30, "getTokenSupply": 60,
            "getTokenLargestAccounts": 120, "getMultipleAccounts": 120,
            "getTokenAccountsByOwner": 120, "getTokenAccounts": 180,
            "getRecentPerformanceSamples": 30, "getEpochInfo": 10}


class NoProvider(Exception):
    pass


class Router:
    def __init__(self, rpc_providers=None, analytics=None, market=None):
        if rpc_providers is None:
            rpc_providers = [SolanaRPC()] + ([HeliusOptional()] if opted_in() else [])
        self.rpc = rpc_providers
        self.analytics = analytics or DefiLlama()
        self.market = market or DexScreener()
        self._fail: dict[tuple[str, str], tuple[int, float, str]] = {}  # (provider, method) -> (count, when, error)
        self.all = [*self.rpc, self.analytics, self.market] + ([] if any(p.declaration.name == "helius_optional" for p in self.rpc)
                                                    else [HeliusOptional()])

    def _usable(self, p, method: str) -> bool:
        """Back off one method on one provider for 60 s after 2 straight failures (other methods keep working)."""
        n, when, _ = self._fail.get((p.declaration.name, method), (0, 0, ""))
        return not (n >= 2 and time.time() - when < 60)

    def rpc_call(self, method: str, params: list | None = None) -> tuple[object, str]:
        """Read local index/cache first, then free RPC, then opted-in Helius."""
        question_budget = _question_budget.get()
        if question_budget is not None:
            if question_budget[0] >= question_budget[1]:
                raise NoProvider("question RPC call cap reached; ask a narrower follow-up")
            question_budget[0] += 1
        if method == "getTransaction" and params and isinstance(params, list):
            row = store.conn().execute("SELECT raw FROM txs WHERE signature=?", (params[0],)).fetchone()
            if row and row[0]:
                return json.loads(zlib.decompress(row[0])), "local_index"
        ttl = RPC_TTLS.get(method)
        if ttl:
            digest = hashlib.sha256(json.dumps([method, params], sort_keys=True, default=str).encode()).hexdigest()
            c = cache.get_or_fetch(f"rpc:v1:{digest}", ttl, lambda: self._upstream_call(method, params), "routed_rpc")
            return tuple(c.value)
        return self._upstream_call(method, params)

    def _upstream_call(self, method: str, params: list | None = None) -> tuple[object, str]:
        errors = []
        order = self.rpc
        if method in PUBLIC_DISABLED:
            order = sorted(self.rpc, key=lambda p: p.declaration.name not in OPT_IN_PROVIDERS)  # opt-in first
        for p in order:
            if not p.supports(method):
                continue
            key = (p.declaration.name, method)
            if not self._usable(p, method):
                errors.append(f"{p.declaration.name}: {method} is rate-limited, retrying after a short pause ({self._fail[key][2]})")
                continue
            try:
                out = p.call(method, params), p.declaration.name
                if method == "getTransaction" and out[0] is not None and p.declaration.name == "helius_optional":
                    # Parsed transactions collected through Helius are reusable in the
                    # local index across website, bot and future investigations.
                    from .index import record_tx
                    record_tx(params[0], out[0], p.declaration.name)
                self._fail.pop(key, None)
                return out
            except (QuotaExceeded, UpstreamError, PermissionError) as e:
                n = self._fail.get(key, (0, 0, ""))[0]
                self._fail[key] = (n + 1, time.time(), str(e)[:120])
                errors.append(f"{p.declaration.name}: {e}")
        raise NoProvider("; ".join(errors) or f"no enabled provider supports {method}")

    def status(self) -> list[dict]:
        return [p.status() for p in self.all]


_router: Router | None = None
_request_router: ContextVar[Router | None] = ContextVar("chain_request_router", default=None)
_question_budget: ContextVar[list[int] | None] = ContextVar("chain_question_rpc_budget", default=None)


@contextmanager
def question_rpc_budget(max_calls: int):
    """Bound routed RPC reads in one plain-English question, including nested tools."""
    token = _question_budget.set([0, max_calls])
    try:
        yield
    finally:
        _question_budget.reset(token)


def get_router() -> Router:
    scoped = _request_router.get()
    if scoped is not None:
        return scoped
    global _router
    if _router is None:
        _router = Router()
    return _router


def set_router(r: Router | None) -> None:
    global _router
    _router = r


@contextmanager
def use_router(router: Router):
    """Route a single request's chain reads without changing other API requests."""
    token = _request_router.set(router)
    try:
        yield
    finally:
        _request_router.reset(token)
