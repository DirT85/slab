"""DefiLlama's free public API: chain-level DEX volume and TVL. No key, documented free use.

These are third-party aggregates: we label them as such and link the source.
"""
from __future__ import annotations

from ..budget import ProviderBudget
from .base import Declaration, Provider

BASE = "https://api.llama.fi"


class DefiLlama(Provider):
    def __init__(self):
        super().__init__()
        self.declaration = Declaration(
            name="defillama", kind="analytics",
            methods=["dex_volume_chain", "tvl_chain_history"],
            historical_coverage="daily series since each protocol was listed",
            pricing="free public API", request_limits="unpublished; SLAB self-limits to 1 req/s",
            monthly_limits="SLAB caps itself at 500 req/day", freshness="daily aggregates, updated within hours",
            license="DefiLlama public data (attribution)", auth="none",
            notes="Third-party aggregate: methodology at https://docs.llama.fi",
        )
        self.budget = ProviderBudget("defillama", rate_per_s=1, burst=2, daily_calls=500)

    def dex_volume(self, chain: str = "solana") -> dict:
        r = self.http("dex_volume_chain", f"{BASE}/overview/dexs/{chain}",
                      params={"excludeTotalDataChart": "false", "excludeTotalDataChartBreakdown": "true",
                              "dataType": "dailyVolume"})
        return r.json()

    def tvl_history(self, chain: str = "Solana") -> list:
        return self.http("tvl_chain_history", f"{BASE}/v2/historicalChainTvl/{chain}").json()
