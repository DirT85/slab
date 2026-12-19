"""Official public Solana RPC (or a user-provided endpoint). Free, rate-limited, light workloads only.

Public mainnet limits (documented by Solana): 100 req / 10 s per IP, 40 req / 10 s per method,
40 concurrent connections, 100 MB / 30 s. We stay well under: 3 req/s, 8,000 req/day by default.
Public nodes keep limited history for some methods; missing data is reported, never guessed.
"""
from __future__ import annotations

import os

from ..budget import ProviderBudget
from .base import Declaration, Provider, UpstreamError

DEFAULT_URL = "https://api.mainnet-beta.solana.com"

METHODS = ["getSignaturesForAddress", "getTransaction", "getAccountInfo", "getBalance", "getTokenSupply",
           "getTokenLargestAccounts", "getRecentPerformanceSamples", "getEpochInfo", "getSlot",
           "getMinimumBalanceForRentExemption", "getMultipleAccounts", "getTokenAccountsByOwner", "getSupply"]


class SolanaRPC(Provider):
    def __init__(self, url: str | None = None, name: str = "solana_rpc"):
        super().__init__()
        self.url = url or os.environ.get("SLAB_SOLANA_RPC", DEFAULT_URL)
        user = self.url != DEFAULT_URL
        self.declaration = Declaration(
            name=name, kind="rpc", methods=METHODS,
            historical_coverage="recent transactions reliable; deep history depends on the node (public nodes may prune)",
            pricing="free" if not user else "user-provided endpoint (owner's own terms)",
            request_limits="public: 100 req/10s/IP, 40 req/10s/method; SLAB self-limits to 3 req/s",
            monthly_limits="none published; SLAB caps itself at 8,000 req/day",
            freshness="live (confirmed commitment)",
            license="public blockchain data",
            auth="none" if not user else "endpoint URL (kept server-side)",
        )
        self.budget = ProviderBudget(name, rate_per_s=float(os.environ.get("SLAB_RPC_RPS", 3)), burst=5,
                                     daily_calls=int(os.environ.get("SLAB_RPC_DAILY", 8000)))
        self._id = 0

    def call(self, method: str, params: list | None = None):
        if method not in METHODS:
            raise ValueError(f"method not allowed: {method}")  # read-only allowlist
        self._id += 1
        r = self.http(method, self.url, json={"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or []})
        body = r.json()
        if "error" in body:
            raise UpstreamError(f"{method}: {body['error'].get('message', body['error'])}")
        return body["result"]

    def ping(self) -> bool:
        try:
            self.call("getSlot")
            return True
        except Exception:
            return False
