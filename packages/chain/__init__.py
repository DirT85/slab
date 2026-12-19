"""SLAB Chain Intelligence (M2.5): provider-independent, zero-cost, read-only Solana data.

Layout:
  result.py     every answer carries definition, period, coverage, source, freshness, limitations
  store.py      one SQLite (WAL) file: cache, quotas, local index
  budget.py     per-provider quotas + rate limits, per-client limits (persisted)
  cache.py      shared cache with TTL, in-flight coalescing and stale fallback
  providers/    solana_rpc (public RPC), public_analytics (DefiLlama), helius_optional (off)
  router.py     picks a provider by capability, health, cost and remaining quota
  index.py      local transaction index (incremental, deduplicated, provenance)
  forensics.py  wallet / token investigations: facts vs hypotheses, evidence links
  metrics.py    network statistics with honest coverage labels
  ask.py        deterministic natural-language intent routing
All tools are read-only: no signing, no keys, no transactions.
"""
