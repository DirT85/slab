"""DexScreener's free public API: per-token DEX pairs, price, liquidity, volume, pair age.

Documented free limit: 300 requests/minute on the token endpoints, no key. SLAB uses 2 req/s
and 3,000/day. Third-party aggregate data: labeled as such, never presented as on-chain fact.
"""
from __future__ import annotations

from ..budget import ProviderBudget
from .base import Declaration, Provider

BASE = "https://api.dexscreener.com"


class DexScreener(Provider):
    def __init__(self):
        super().__init__()
        self.declaration = Declaration(
            name="dexscreener", kind="analytics", methods=["token_pairs"],
            historical_coverage="current state + rolling 5m/1h/6h/24h windows",
            pricing="free public API", request_limits="300 req/min documented; SLAB self-limits to 2 req/s",
            monthly_limits="SLAB caps itself at 3,000 req/day", freshness="near real time",
            license="DexScreener API terms (attribution)", auth="none",
            notes="Third-party aggregate: prices and liquidity are DexScreener's figures.",
        )
        self.budget = ProviderBudget("dexscreener", rate_per_s=2, burst=4, daily_calls=3000)

    def token_pairs(self, mint: str) -> list:
        return self.http("token_pairs", f"{BASE}/tokens/v1/solana/{mint}").json() or []
