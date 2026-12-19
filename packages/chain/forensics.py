"""Wallet and token investigations. Facts are things the chain shows; hypotheses are labeled.

Rules (amendment §10): evidence links for every fact, no ownership claims from shared funding
alone, no accusations, no attempts to identify people behind addresses.
"""
from __future__ import annotations

import time
from decimal import Decimal

from . import cache
from .index import get_tx, signatures, walk_to_oldest
from .result import Answer, Evidence, account_link, tx_link
from .router import NoProvider, get_router

TOKEN_PROGRAMS = {"TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA": "SPL Token",
                  "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb": "Token-2022"}
LAMPORTS = Decimal(1_000_000_000)


def _ts(t):
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t)) if t else "unknown time"


def account_kind(address: str) -> dict:
    """What is this address? (wallet, token mint, token account, program, empty)"""
    def fetch():
        info, src = get_router().rpc_call("getAccountInfo", [address, {"encoding": "jsonParsed", "commitment": "confirmed"}])
        v = (info or {}).get("value")
        if not v:
            return {"kind": "empty", "source": src}
        data = v.get("data")
        parsed = data.get("parsed") if isinstance(data, dict) else None
        owner = v.get("owner")
        if owner in TOKEN_PROGRAMS and parsed:
            return {"kind": "mint" if parsed.get("type") == "mint" else "token_account", "program": TOKEN_PROGRAMS[owner],
                    "parsed": parsed.get("info"), "lamports": v.get("lamports"), "source": src}
        if v.get("executable"):
            return {"kind": "program", "owner": owner, "source": src}
        return {"kind": "wallet" if owner == "11111111111111111111111111111111" else "account", "owner": owner,
                "lamports": v.get("lamports"), "source": src}
    return cache.get_or_fetch(f"kind:{address}", 300, fetch, "solana_rpc").value


def wallet_history(address: str, question: str = "", limit: int = 20) -> Answer:
    q = question or f"history of {address}"
    try:
        c = cache.get_or_fetch(f"sigs:{address}:{limit}", 60, lambda: signatures(address, limit=limit)[0], "solana_rpc")
    except NoProvider as e:
        return Answer(q, "wallet_history", "unavailable", f"Couldn't reach a data source: {e}", limitations=[str(e)])
    sigs = c.value or []
    a = Answer(q, "wallet_history", "ok" if sigs else "incomplete",
               f"{len(sigs)} most recent transactions for {address}." if sigs else "No transactions found for this address.",
               metric_definition="Transaction signatures that reference this address, newest first.",
               period=f"{_ts(sigs[-1].get('blockTime'))} → {_ts(sigs[0].get('blockTime'))}" if sigs else "",
               coverage=f"newest {limit} only (more on request)", source=["solana_rpc getSignaturesForAddress"],
               observed_at=c.stored_at, verification="on-chain evidence", cached=c.cached, stale=c.stale)
    a.data["transactions"] = [{"signature": s["signature"], "time": _ts(s.get("blockTime")), "slot": s.get("slot"),
                               "failed": s.get("err") is not None, "memo": s.get("memo")} for s in sigs]
    a.evidence = [Evidence("account", address, account_link(address))] + [
        Evidence("tx", s["signature"], tx_link(s["signature"])) for s in sigs[:5]]
    a.facts = [f"{sum(1 for s in sigs if s.get('err') is None)} succeeded, {sum(1 for s in sigs if s.get('err') is not None)} failed (of the {len(sigs)} shown)."]
    return a


def recent_moves(mint: str) -> Answer:
    """Decode a small sample of mint-referencing transactions via the existing index."""
    history = wallet_history(mint, limit=6)
    a = Answer(mint, "token_moves", history.status, history.summary, source=list(history.source),
               coverage=history.coverage, period=history.period, observed_at=history.observed_at,
               cached=history.cached, stale=history.stale, data={"moves": []},
               limitations=[*history.limitations, "Only transactions referencing the mint are sampled. "
                            "Balance changes can include swaps, transfers, minting and burns."])
    if history.status == "unavailable":
        return a
    for row in history.data["transactions"]:
        if row["failed"]:
            continue
        try:
            _, details, source = get_tx(row["signature"])
        except NoProvider:
            a.status = "incomplete"
            a.limitations.append("The provider stopped returning transaction details.")
            break
        if not details or details["err"]:
            a.status = "incomplete"
            continue
        if source not in a.source:
            a.source.append(source)
        for owner, token, delta in details["token_changes"]:
            if token == mint:
                a.data["moves"].append({"wallet": owner, "delta": delta, "time": row["time"],
                                        "signature": row["signature"]})
    a.summary = f"{len(a.data['moves'])} wallet balance changes found in the recent sample."
    return a


def funding_source(address: str, question: str = "", max_pages: int = 5) -> Answer:
    """Where did this wallet's first SOL come from? Walk to its oldest transaction, then read it."""
    q = question or f"initial funding of {address}"
    a = Answer(q, "funding_source", "ok", "", metric_definition="The SOL transfer(s) into this address in its oldest known transaction.",
               source=["solana_rpc getSignaturesForAddress", "solana_rpc getTransaction"], verification="on-chain evidence")
    try:
        w = walk_to_oldest(address, max_pages=max_pages)
    except NoProvider as e:
        return Answer(q, "funding_source", "unavailable", f"Couldn't reach a data source: {e}", limitations=[str(e)])
    if not w["oldest_sig"]:
        a.status, a.summary = "incomplete", "This address has no transactions on record."
        return a
    a.coverage = f"walked {w['signatures_seen']:,} signatures; " + ("reached the wallet's first transaction" if w["reached_start"]
                                                                   else "did NOT reach the first transaction yet")
    if not w["reached_start"]:
        a.status = "incomplete"
        a.summary = (f"This is a very active address: walked back {w['signatures_seen']:,} transactions and haven't reached its "
                     f"first one yet. Ask again to keep walking back (progress is saved).")
        a.limitations.append("Funding source is only reported once the wallet's first transaction is reached.")
        a.evidence.append(Evidence("account", address, account_link(address)))
        return a
    try:
        tx, d, src = get_tx(w["oldest_sig"])
    except NoProvider as e:
        return Answer(q, "funding_source", "unavailable", f"Couldn't fetch the oldest transaction: {e}", limitations=[str(e)])
    if tx is None:
        a.status = "incomplete"
        a.summary = "The oldest transaction exists but the node returned no details (history may be pruned on this RPC)."
        a.limitations.append("Public RPC may not serve old transactions; an archival source would be needed.")
        a.evidence.append(Evidence("tx", w["oldest_sig"], tx_link(w["oldest_sig"])))
        return a
    when = _ts(tx.get("blockTime"))
    incoming = [t for t in d["transfers"] if t["destination"] == address]
    a.period = when
    a.evidence.append(Evidence("tx", w["oldest_sig"], tx_link(w["oldest_sig"]), "oldest known transaction"))
    if incoming:
        for t in incoming:
            a.facts.append(f"{Decimal(t['lamports']) / LAMPORTS} SOL from {t['source']} on {when}.")
            a.evidence.append(Evidence("account", t["source"], account_link(t["source"]), "sender"))
        top = max(incoming, key=lambda t: t["lamports"])
        a.data["funder"] = top["source"]
        a.summary = (f"{'First known' if w['reached_start'] else 'Earliest found'} funding: "
                     f"{Decimal(top['lamports']) / LAMPORTS} SOL from {top['source']} ({when}).")
        a.hypotheses.append("The sender may be an exchange or service wallet; a shared funder alone does not show common ownership.")
    else:
        a.summary = f"The oldest known transaction ({when}) has no plain SOL transfer into this address."
        a.facts.append(f"Fee payer of that transaction: {d['fee_payer']}.")
        a.data["fee_payer"] = d["fee_payer"]
        if d["fee_payer"] and d["fee_payer"] != address:
            a.hypotheses.append(f"The account may have been created and funded by {d['fee_payer']} (it paid the fee).")
    return a


def token_report(mint: str, question: str = "") -> Answer:
    q = question or f"token report for {mint}"
    r = get_router()
    try:
        kind = account_kind(mint)
        if kind.get("kind") == "empty":
            return Answer(q, "token_report", "unavailable", f"{mint} has no account right now: it was closed, or never existed. "
                          "Ask who created it to see its history.", evidence=[Evidence("account", mint, account_link(mint))])
        if kind.get("kind") != "mint":
            return Answer(q, "token_report", "unavailable", f"{mint} is not a token mint (it looks like: {kind.get('kind')}).")
        info = kind["parsed"]
        sup = cache.get_or_fetch(f"supply:{mint}", 120, lambda: r.rpc_call("getTokenSupply", [mint])[0]["value"], "solana_rpc")
    except NoProvider as e:
        return Answer(q, "token_report", "unavailable", f"Couldn't reach a data source: {e}", limitations=[str(e)])
    supply = Decimal(sup.value["uiAmountString"])
    holders_err = ""
    top, top_v, owners_v = sup, [], []
    if supply:
        try:
            top = cache.get_or_fetch(f"largest:{mint}", 300, lambda: r.rpc_call(
                "getTokenLargestAccounts", [mint, {"commitment": "confirmed"}])[0]["value"], "solana_rpc")
            top_v = top.value
            accts = [t["address"] for t in top_v]
            if accts:
                owners_v = cache.get_or_fetch(f"owners:{mint}", 600, lambda: [
                    (v or {}).get("data", {}).get("parsed", {}).get("info", {}).get("owner")
                    for v in r.rpc_call("getMultipleAccounts", [accts, {"encoding": "jsonParsed"}])[0]["value"]
                ], "solana_rpc").value
        except NoProvider as e:
            holders_err = str(e)
    holders = []
    for t, owner in zip(top_v, owners_v):
        amt = Decimal(t["uiAmountString"])
        holders.append({"token_account": t["address"], "owner": owner, "amount": str(amt),
                        "pct": float(amt / supply * 100) if supply else None})
    pct = lambda n: float(sum(Decimal(h["amount"]) for h in holders[:n]) / supply * 100) if supply else None  # noqa: E731
    a = Answer(q, "token_report", "ok", "", metric_definition="Supply, authorities and share held by the largest token accounts.",
               coverage=f"largest {len(holders)} token accounts (RPC maximum is 20)", period="current (confirmed)",
               source=["solana_rpc getAccountInfo", "getTokenSupply", "getTokenLargestAccounts", "getMultipleAccounts"],
               observed_at=min(sup.stored_at, top.stored_at), verification="on-chain evidence",
               cached=sup.cached and top.cached, stale=sup.stale or top.stale)
    ma, fa = info.get("mintAuthority"), info.get("freezeAuthority")
    a.facts += [f"Program: {kind['program']}. Decimals: {info.get('decimals')}. Supply: {supply:,}.",
                f"Mint authority: {ma or 'none (revoked — no more tokens can be minted)'}.",
                f"Freeze authority: {fa or 'none (revoked — holders cannot be frozen)'}."]
    if holders_err:
        a.status = "incomplete"
        a.limitations.insert(0, f"Largest holders unavailable right now ({holders_err[:120]}). Public RPC heavily limits this method for very large tokens.")
    if holders:
        a.facts.append(f"Top holder account: {holders[0]['pct']:.2f}% of supply; top 10: {pct(10):.2f}%; top {len(holders)}: {pct(len(holders)):.2f}%.")
    if ma:
        a.hypotheses.append("An active mint authority means supply can still be increased by its holder.")
    if fa:
        a.hypotheses.append("An active freeze authority means the holder of it can freeze token accounts.")
    a.limitations += ["Largest accounts may be liquidity pools, exchanges or burn addresses — high concentration is not by itself suspicious.",
                      "Holder count is not available from standard RPC without a full account scan."]
    a.summary = (f"Supply {supply:,}; mint authority {'active' if ma else 'revoked'}, freeze authority {'active' if fa else 'revoked'}; "
                 f"top 10 accounts hold {pct(10):.1f}%." if holders else
                 f"Supply {supply:,}; mint authority {'active' if ma else 'revoked'}, freeze authority {'active' if fa else 'revoked'}"
                 + ("; holder breakdown unavailable right now." if holders_err else "; no holders yet."))
    a.data = {"mint": mint, "decimals": info.get("decimals"), "supply": str(supply), "mint_authority": ma,
              "freeze_authority": fa, "holders": holders}
    a.evidence = [Evidence("account", mint, account_link(mint), "mint")] + [
        Evidence("account", h["token_account"], account_link(h["token_account"]), f"{h['pct']:.2f}%") for h in holders[:5]]
    return a


INIT_MINT = {"initializeMint", "initializeMint2"}


def _mints_created(tx: dict) -> list[str]:
    """Mints initialized in this transaction (top-level or inner instructions)."""
    msg = tx["transaction"]["message"]
    ixs = list(msg.get("instructions", []))
    for inner in (tx.get("meta") or {}).get("innerInstructions") or []:
        ixs.extend(inner.get("instructions", []))
    out = []
    for ix in ixs:
        p = ix.get("parsed")
        if ix.get("programId") in TOKEN_PROGRAMS and isinstance(p, dict) and p.get("type") in INIT_MINT:
            m = p.get("info", {}).get("mint")
            if m and m not in out:
                out.append(m)
    return out


def token_origin(mint: str, question: str = "", scan_limit: int = 40) -> Answer:
    """Who paid to create this mint, and which other mints that wallet created (bounded scan)."""
    q = question or f"origin of token {mint}"
    a = Answer(q, "token_origin", "ok", "", metric_definition="Creator = fee payer of the transaction that initialized the mint.",
               source=["solana_rpc getSignaturesForAddress", "solana_rpc getTransaction"], verification="on-chain evidence")
    try:
        w = walk_to_oldest(mint, max_pages=3)
        if not w["oldest_sig"]:
            return Answer(q, "token_origin", "unavailable", "No transactions found for this mint.")
        if not w["reached_start"]:
            a.status = "incomplete"
            a.summary = "This token is old and busy — I couldn't reach its birth within my lookup budget."
            a.coverage = f"walked {w['signatures_seen']:,} mint transactions; creation not reached"
            a.evidence.append(Evidence("account", mint, account_link(mint)))
            return a
        tx, d, _ = get_tx(w["oldest_sig"])
    except NoProvider as e:
        return Answer(q, "token_origin", "unavailable", f"Couldn't reach a data source: {e}", limitations=[str(e)])
    if tx is None:
        return Answer(q, "token_origin", "incomplete", "The creation transaction exists but this RPC returned no details (history pruned).",
                      evidence=[Evidence("tx", w["oldest_sig"], tx_link(w["oldest_sig"]))])
    creator, when = d["fee_payer"], _ts(tx.get("blockTime"))
    created_here = mint in _mints_created(tx)
    a.period = when
    a.facts.append(f"{'Mint initialized' if created_here else 'Oldest transaction'} on {when}; fee paid by {creator}.")
    a.evidence += [Evidence("tx", w["oldest_sig"], tx_link(w["oldest_sig"]), "creation" if created_here else "oldest transaction"),
                   Evidence("account", creator, account_link(creator), "creator (fee payer)")]
    if not created_here:
        a.limitations.append("The oldest transaction doesn't show the mint being initialized; the creator may differ.")
    # other mints by the same wallet: scan its newest transactions (bounded, resumable via the local index)
    others, scanned = [], 0
    try:
        sigs, _ = signatures(creator, limit=scan_limit)
        for s in sigs:
            if s.get("err") is not None:
                continue
            t, _, _ = get_tx(s["signature"])
            scanned += 1
            if t:
                for m in _mints_created(t):
                    if m != mint and m not in [o["mint"] for o in others]:
                        others.append({"mint": m, "time": _ts(t.get("blockTime")), "signature": s["signature"]})
    except NoProvider as e:
        a.status = "incomplete"
        a.limitations.append(f"Stopped scanning the creator's history early: {str(e)[:120]}")
    a.coverage = f"creator's newest {scanned} successful transactions scanned for other mints"
    a.limitations.append(f"Only the creator's newest {scan_limit} transactions are checked; older launches may be missed.")
    for o in others[:10]:
        a.facts.append(f"Same wallet initialized mint {o['mint']} on {o['time']}.")
        a.evidence.append(Evidence("tx", o["signature"], tx_link(o["signature"]), f"created {o['mint'][:8]}…"))
    if len(others) > 10:
        a.facts.append(f"…and {len(others) - 10} more (full list in the data).")
    if others:
        a.hypotheses.append("Several launches from one wallet is common for launchpads and deployer tools; it is not by itself evidence of wrongdoing.")
    a.data = {"mint": mint, "creator": creator, "creation_confirmed": created_here,
              "created_at": tx.get("blockTime"), "other_mints": others}
    a.summary = f"Created {when} by {creator}" + (f"; that wallet also created {len(others)} other token(s) in its recent history." if others
                                                   else "; no other token launches in its recent history.")
    return a


def market(mint: str, question: str = "") -> Answer:
    """Price, liquidity, volume and trading age from DexScreener (third-party), best pair first."""
    q = question or f"market for {mint}"
    try:
        c = cache.get_or_fetch(f"dex:{mint}", 60, lambda: get_router().market.token_pairs(mint), "dexscreener")
    except Exception as e:
        return Answer(q, "market", "unavailable", f"Market data source unavailable: {str(e)[:150]}", limitations=[str(e)[:150]])
    pairs = sorted(c.value or [], key=lambda p: (p.get("liquidity") or {}).get("usd") or 0, reverse=True)
    if not pairs:
        return Answer(q, "market", "unavailable", "No DEX trading pairs found for this token (not trading yet, or not tracked).",
                      source=["DexScreener"], observed_at=c.stored_at, cached=c.cached)
    p = pairs[0]
    liq, vol, tx = p.get("liquidity") or {}, p.get("volume") or {}, (p.get("txns") or {}).get("h24") or {}
    name = (p.get("baseToken") or {}).get("symbol") or mint[:6]
    age_h = (time.time() * 1000 - p["pairCreatedAt"]) / 3.6e6 if p.get("pairCreatedAt") else None
    age = (f"{age_h:.1f} hours" if age_h < 48 else f"{age_h / 24:.0f} days") if age_h is not None else "unknown"
    a = Answer(q, "market", "ok",
               f"{name}: ${float(p.get('priceUsd') or 0):.6g}, liquidity ${(liq.get('usd') or 0):,.0f}, "
               f"24h volume ${(vol.get('h24') or 0):,.0f}, trading for {age}.",
               metric_definition="Figures for the most liquid DEX pair, as reported by DexScreener.",
               period="now; volume and trade counts over rolling windows",
               coverage=f"{len(pairs)} pair(s) found; showing the most liquid ({p.get('dexId')})",
               source=["DexScreener /tokens/v1/solana"], observed_at=c.stored_at,
               verification="third-party aggregate", cached=c.cached, stale=c.stale)
    a.facts = [f"Pair {p.get('pairAddress')} on {p.get('dexId')}: price ${p.get('priceUsd')}, market cap ${(p.get('marketCap') or 0):,.0f}.",
               f"Liquidity ${(liq.get('usd') or 0):,.0f}. Volume: 5m ${(vol.get('m5') or 0):,.0f}, 1h ${(vol.get('h1') or 0):,.0f}, 24h ${(vol.get('h24') or 0):,.0f}.",
               f"24h trades: {tx.get('buys', 0)} buys, {tx.get('sells', 0)} sells."]
    if age_h is not None and age_h < 24:
        a.hypotheses.append("Very new pair: price and liquidity can change sharply.")
    if (liq.get("usd") or 0) < 10_000:
        a.hypotheses.append("Low liquidity: a single trade can move the price a lot.")
    a.limitations = ["Third-party data from DexScreener, not re-computed from chain data by SLAB.",
                     "Trade counts are transactions, not unique traders."]
    a.evidence = [Evidence("api", p.get("pairAddress", ""), p.get("url") or f"https://dexscreener.com/solana/{p.get('pairAddress')}", "pair"),
                  Evidence("account", p.get("pairAddress", ""), account_link(p.get("pairAddress", "")), "pool account")]
    a.data = {"pairs": [{"dex": x.get("dexId"), "pair": x.get("pairAddress"), "price_usd": x.get("priceUsd"),
                         "base_mint": (x.get("baseToken") or {}).get("address"), "market_cap": x.get("marketCap"),
                         "change_1h": (x.get("priceChange") or {}).get("h1"),
                         "change_24h": (x.get("priceChange") or {}).get("h24"),
                         "liquidity_usd": (x.get("liquidity") or {}).get("usd"), "volume_h24": (x.get("volume") or {}).get("h24"),
                         "created": x.get("pairCreatedAt"), "url": x.get("url")} for x in pairs[:10]]}
    return a
