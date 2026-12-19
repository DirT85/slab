"""Network statistics, each with a definition and an honest coverage label (amendment §11)."""
from __future__ import annotations

import re
import time

from . import cache
from .result import Answer, Evidence
from .router import NoProvider, get_router


def network_activity(question: str = "") -> Answer:
    q = question or "Solana network activity"
    r = get_router()
    try:
        c = cache.get_or_fetch("perf:30", 60, lambda: r.rpc_call("getRecentPerformanceSamples", [30])[0], "solana_rpc")
        e = cache.get_or_fetch("epoch", 60, lambda: r.rpc_call("getEpochInfo")[0], "solana_rpc")
    except NoProvider as ex:
        return Answer(q, "network_activity", "unavailable", f"Couldn't reach a data source: {ex}", limitations=[str(ex)])
    s = c.value
    secs = sum(x["samplePeriodSecs"] for x in s)
    tx = sum(x["numTransactions"] for x in s)
    nonvote = sum(x.get("numNonVoteTransactions", 0) for x in s)
    slots = sum(x["numSlots"] for x in s)
    ep = e.value
    a = Answer(q, "network_activity", "ok",
               f"Over the last {secs // 60} minutes: {tx / secs:,.0f} transactions/s total, {nonvote / secs:,.0f} non-vote (user) transactions/s.",
               metric_definition="Transactions per second from validator performance samples; 'non-vote' excludes validator consensus votes.",
               period=f"last {secs // 60} minutes", coverage="whole network, sampled over ~60 s windows",
               source=["solana_rpc getRecentPerformanceSamples", "getEpochInfo"], observed_at=c.stored_at,
               verification="validator-reported samples", cached=c.cached, stale=c.stale)
    a.facts = [f"Total TPS {tx / secs:,.0f}; non-vote TPS {nonvote / secs:,.0f}; {slots / secs:.2f} slots/s.",
               f"Epoch {ep['epoch']}, {ep['slotIndex'] / ep['slotsInEpoch'] * 100:.1f}% complete, slot {ep['absoluteSlot']:,}."]
    if nonvote == tx:
        a.facts.append("Vote transactions don't appear in these samples, so total and non-vote counts are equal.")
    a.limitations = ["Transactions are not users: one wallet can send many transactions."]
    a.data = {"tps_total": tx / secs, "tps_nonvote": nonvote / secs, "window_s": secs, "epoch": ep,
              "samples": [{"slot": x["slot"], "tx": x["numTransactions"], "nonvote": x.get("numNonVoteTransactions"),
                           "secs": x["samplePeriodSecs"]} for x in s]}
    return a


def dex_volume(question: str = "", day: str = "yesterday") -> Answer:
    q = question or "Solana DEX volume yesterday"
    r = get_router()
    try:
        c = cache.get_or_fetch("llama:dex:solana", 1800, lambda: r.analytics.dex_volume("solana"), "defillama")
    except Exception as ex:
        return Answer(q, "dex_volume", "unavailable", f"DEX volume source unavailable: {ex}", limitations=[str(ex)])
    d = c.value
    chart = d.get("totalDataChart") or []
    today0 = int(time.time()) // 86400 * 86400
    complete = [p for p in chart if p[0] < today0]  # only finished UTC days
    if not complete:
        return Answer(q, "dex_volume", "incomplete", "No completed day in the source data.", source=["DefiLlama"])
    ts, vol = complete[-1]
    note = (" Today isn't over yet, so this is the last full day."
            if re.search(r"\b(?:today|right now|now|current(?:ly)?|so far)\b", question or "", re.I) else "")
    a = Answer(q, "dex_volume", "ok", f"Solana DEX volume on {time.strftime('%Y-%m-%d', time.gmtime(ts))} (UTC): ${vol:,.0f}.{note}",
               metric_definition="Sum of daily trading volume across Solana DEXs tracked by DefiLlama (swaps, not plain transfers; "
                                 "DefiLlama de-duplicates aggregator-routed swaps).",
               period=f"{time.strftime('%Y-%m-%d', time.gmtime(ts))} 00:00–24:00 UTC",
               coverage=f"{len(d.get('protocols') or [])} DEX protocols tracked by DefiLlama",
               source=["DefiLlama /overview/dexs/solana"], observed_at=c.stored_at,
               verification="third-party aggregate", cached=c.cached, stale=c.stale)
    a.limitations = ["Third-party aggregate: not independently re-computed from chain data by SLAB yet.",
                     "DEXs DefiLlama does not track are not included."]
    a.evidence = [Evidence("api", "defillama", "https://defillama.com/dexs/chain/solana", "source dashboard")]
    a.data = {"day": ts, "volume_usd": vol, "last_7d": [{"day": p[0], "usd": p[1]} for p in complete[-7:]]}
    return a
