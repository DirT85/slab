"""Deterministic intent routing for plain-English chain questions (amendment §9).

No model decides anything here yet: validated templates + regexes, so answers are predictable
and every upstream call goes through the cache and quotas. Unknown questions get a list of
what SLAB can answer instead of a guess.
"""
from __future__ import annotations

import os
import re

from . import context, forensics, graph, intelligence, launch, metrics, readable, rugcheck, token_meta
from .result import Answer

ADDR = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")
MAX_COMPOUND_WALLETS = 5
MAX_TOOL_CALLS = 6  # one holder lookup plus at most five bounded wallet histories
MAX_RPC_CALLS_PER_QUESTION = 12
HOLDER_HISTORY = re.compile(r"\b(?:recent\s+)?(?:transactions?|history|activity|txs?)\b", re.I)
RANK = re.compile(r"\b(?:holder\s*#?\s*|#)(\d{1,2})\b", re.I)
TOP = re.compile(r"\btop\s+(\d{1,3})\b", re.I)

CAN_ANSWER = [
    "What was Solana's DEX volume yesterday?",
    "How busy is Solana right now? (transactions per second)",
    "Where did <wallet> get its first SOL?",
    "Show the recent transactions of <wallet>",
    "Price, liquidity and volume of <token mint>",
    "Who created <token mint>, and what other tokens did they launch?",
    "How concentrated is <token mint>? / Can <token mint> still be minted or frozen?",
    "Are the holders of <token mint> connected or funded by the same wallet?",
    "Was <token mint> bundled, sniped, or bought by linked early wallets?",
    "Paste any address to get an overview",
    "Rug check <token mint> — bounded token signals",
    "Show a bubble map of <token mint> and connected wallets",
    "Investigate wallet <address> and its historical transfer relationships",
]

INTENTS = [
    ("bubble_map", re.compile(r"\b(bubble\s*map|holder\s*bubbles?|map\s+(?:the\s+)?holders?)\b", re.I), True),
    ("wallet_relationships", re.compile(r"\b(investigate\s+wallet|wallet\s+(?:relationship|graph|connections)|historical\s+wallet\s+relationships)\b", re.I), True),
    ("rug_check", re.compile(r"\b(rug\s*check|is\s+\S+\s+(?:safe|a\s+rug)|check\s+(?:this\s+)?token)\b", re.I), True),
    ("dex_volume", re.compile(r"\b(?:solana|dex|swap|trading)\b.*\bvolume\b|\bvolume\b.*\b(?:solana|dex|swap|trading)\b", re.I), False),
    ("market", re.compile(r"\b(price|liquidity|market ?cap|mcap|volume|chart|pump(ing)?|dump(ing)?|trading)\b", re.I), True),
    ("active_wallets", re.compile(r"\b(active|unique)\s+(wallets?|addresses|users|signers)\b", re.I), False),
    ("treasury", re.compile(r"\bslab\b.*\b(treasury|funding|funds|spent|received)\b", re.I), False),
    ("network_activity", re.compile(r"\b(tps|busy|throughput|network activity|transactions per second|congest)", re.I), False),
    ("launch_early_buyers", re.compile(r"\b(bundle(d)?|snipe(r|rs|d)?|early buyers?|first buyers?|insiders?)\b|"
                                       r"\b(first|earliest|early)\s+(\w+\s+){0,2}(to\s+)?(buy|bought|purchase[ds]?|ape[ds]?)\b|"
                                       r"\bwho\s+(bought|aped|got in)\s+(it\s+|this\s+)?first\b", re.I), True),
    ("holder_graph", re.compile(r"\b(connected|linked|same funder|bundle|sybil|cluster)\b", re.I), True),
    ("funding_source", re.compile(r"\b(fund(ed|ing)?|first sol|initial|where did .* (get|come))\b", re.I), True),
    ("token_origin", re.compile(r"\b(deploy(er|ed|s)?|creat(or|ed|es)|who (made|launched|minted|devs?|owns)|launched by|devs?|developer|dev wallet|other (tokens|coins|launches)|rug ?pull(er)?)\b", re.I), True),
    ("token_report", re.compile(r"\b(concentrat\w*|holders?|supply|mint(ed)? authority|freez\w*|frozen|minted|rug|token|safe)\b", re.I), True),
    ("wallet_history", re.compile(r"\b(history|transactions?|activity|txs?)\b", re.I), True),
]


def classify(q: str, session: str | None = None) -> tuple[str, str | None]:
    m = ADDR.search(q)
    addr = m.group(0) if m else None
    subject = context.get(session)
    lower = q.lower()
    if HOLDER_HISTORY.search(q) and (TOP.search(q) or RANK.search(q) or "top holder" in lower or "those wallets" in lower):
        return "holder_history", addr or subject.mint
    if re.search(r"\b(?:top\s*\d+|holders?|top ten|top 10)\b", q, re.I) and not re.search(r"connected|linked|same funder|bubble", q, re.I):
        return "holders", addr or subject.mint
    if re.search(r"\b(?:dev|creator)\b.*\b(?:still holding|hold|owns?)\b", q, re.I):
        return "creator_holding", addr or subject.mint
    if re.search(r"\b(?:biggest|largest|top)\s+holdings?\b", q, re.I):
        return "wallet_holdings", addr or subject.wallet
    for name, rx, needs_addr in INTENTS:
        if rx.search(q):
            if not needs_addr:
                return name, addr
            wallet_intent = name in {"funding_source", "wallet_history", "wallet_relationships"}
            return name, addr or (subject.wallet if wallet_intent else subject.mint)
    if addr:
        return "address_overview", addr
    return "unknown", None


def _holders(q: str, mint: str, session: str | None, count: int = 10) -> Answer:
    a = forensics.token_report(mint, q)
    rows = (a.data or {}).get("holders") or []
    context.remember(session, mint=mint, holders=rows)
    if not rows:
        return a
    count = max(1, min(count, 20))
    a.coverage = f"largest {len(rows)} token accounts; accounts can share an owner"
    return readable.holder_rows(a, list(range(1, count + 1)))


def _holder_history(q: str, mint: str, session: str | None) -> Answer:
    rank = RANK.search(q)
    top = TOP.search(q)
    wanted = [int(rank.group(1))] if rank else list(range(1, min(int(top.group(1)) if top else 1 if "top holder" in q.lower() else 5, MAX_COMPOUND_WALLETS) + 1))
    if len(wanted) + 1 > MAX_TOOL_CALLS or any(n < 1 or n > 20 for n in wanted):
        return Answer(q, "holder_history", "unavailable", "I can check up to five of the top 20 holders at once.")
    report = _holders(q, mint, session, max(wanted))
    rows = (report.data or {}).get("holders") or []
    if not rows:
        return report
    histories = {}
    for n in wanted:
        if n > len(rows):
            continue
        owner = rows[n - 1].get("owner")
        if not owner:
            continue
        h = forensics.wallet_history(owner, q, limit=5)
        histories[n] = h
    out = readable.holder_rows(report, wanted, histories)
    out.coverage = f"top {len(rows)} token accounts; newest three parsed transactions per requested owner"
    out.data["histories"] = [{"rank": rank, "owner": rows[rank-1].get("owner"), "answer": history.to_dict()}
                             for rank, history in histories.items()]
    if any(h.status != "ok" for h in histories.values()):
        out.status = "incomplete"
    return out


def _ask(q: str, session: str | None = None) -> Answer:
    q = q.strip()[:500]
    intent, addr = classify(q, session)
    if intent in {"holders", "holder_history", "creator_holding", "wallet_holdings"} and not addr:
        return Answer(q, intent, "unavailable", "Which address? Send a mint address and I'll put the chain to work.")
    if intent == "holders":
        top = TOP.search(q)
        return _holders(q, addr, session, int(top.group(1)) if top else 10)
    if intent == "holder_history":
        return _holder_history(q, addr, session)
    if intent == "creator_holding":
        context.remember(session, mint=addr)
        origin = forensics.token_origin(addr, q, scan_limit=1)
        creator = origin.data.get("creator") if origin.status == "ok" else None
        if not creator:
            return origin
        from .router import get_router, NoProvider
        try:
            value, source = get_router().rpc_call("getTokenAccountsByOwner", [creator, {"mint": addr}, {"encoding": "jsonParsed"}])
            balances = [float(v["account"]["data"]["parsed"]["info"]["tokenAmount"]["uiAmountString"])
                        for v in value.get("value", [])]
        except (NoProvider, KeyError, ValueError) as exc:
            return Answer(q, intent, "unavailable", f"Creator balance unavailable: {str(exc)[:120]}")
        origin.intent = intent
        origin.summary = f"Creation fee payer {creator} currently holds {sum(balances):g} tokens across {len(balances)} token accounts."
        origin.source.append(source)
        origin.data["creator_current_balance"] = sum(balances)
        return origin
    if intent == "wallet_holdings":
        context.remember(session, wallet=addr)
        from .router import get_router, NoProvider
        try:
            value, source = get_router().rpc_call("getTokenAccountsByOwner", [addr, {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"}, {"encoding": "jsonParsed"}])
        except NoProvider as exc:
            return Answer(q, intent, "unavailable", f"Wallet holdings unavailable: {exc}")
        rows = [(v["account"]["data"]["parsed"]["info"]["mint"],
                 float(v["account"]["data"]["parsed"]["info"]["tokenAmount"]["uiAmountString"]))
                for v in value.get("value", [])]
        rows.sort(key=lambda row: row[1], reverse=True)
        metadata = token_meta.token_meta_batch([mint for mint, _ in rows[:5]], rpc_fallback_limit=1)
        return Answer(q, intent, "ok", f"Largest token balances in {addr} (by token units, not USD): " +
                      "; ".join(f"{token_meta.label(mint, metadata.get(mint))} ({mint}): {amount:g}" for mint, amount in rows[:5]),
                      source=[source], data={"holdings": rows[:5], "token_metas": metadata})
    if addr and session:
        if intent in {"funding_source", "wallet_history", "wallet_relationships"}:
            context.remember(session, wallet=addr)
        elif intent not in {"dex_volume", "network_activity"}:
            context.remember(session, mint=addr)
    if intent not in {"unknown", "dex_volume", "network_activity", "active_wallets", "treasury"} and not addr:
        return Answer(q, intent, "unavailable", "Which mint address? Send one so I can check the chain.")
    if intent == "dex_volume":
        return metrics.dex_volume(q)
    if intent == "network_activity":
        return metrics.network_activity(q)
    if intent == "active_wallets":
        return Answer(q, intent, "unavailable",
                      "SLAB can't count active wallets network-wide yet: that needs every block of the day, which free "
                      "public RPC limits don't allow. Showing a sample as if it were the total would be misleading.",
                      limitations=["Requires full block ingestion or a licensed dataset (planned, treasury-dependent)."],
                      metric_definition="Distinct fee-paying signers per UTC day (not the same as people).")
    if intent == "treasury":
        t = os.environ.get("SLAB_TREASURY")
        if not t:
            return Answer(q, intent, "unavailable", "SLAB has no treasury address configured yet, so it has received and spent nothing.",
                          facts=["No treasury address is set (SLAB_TREASURY)."])
        return forensics.wallet_history(t, q)
    if intent == "funding_source":
        return forensics.funding_source(addr, q)
    if intent == "bubble_map":
        return intelligence.bubble_map(addr)
    if intent == "wallet_relationships":
        return intelligence.wallet_relationships(addr)
    if intent == "rug_check":
        return rugcheck.rug_check(addr, q)
    if intent == "holder_graph":
        return graph.holder_graph(addr)
    if intent == "launch_early_buyers":
        return launch.early_buyers(addr)
    if intent == "wallet_history":
        return forensics.wallet_history(addr, q)
    if intent == "market":
        return forensics.market(addr, q)
    if intent == "token_origin":
        return forensics.token_origin(addr, q)
    if intent == "token_report":
        return forensics.token_report(addr, q)
    if intent == "address_overview":
        kind = forensics.account_kind(addr).get("kind")
        if kind == "mint":
            return forensics.token_report(addr, q)
        return forensics.wallet_history(addr, q)
    return Answer(q, "unknown", "unavailable", "I don't know how to answer that yet. Try one of these:",
                  facts=CAN_ANSWER)


def ask(q: str, session: str | None = None) -> Answer:
    """Apply one deterministic, data-only voice line after tool execution."""
    from .router import question_rpc_budget
    with question_rpc_budget(MAX_RPC_CALLS_PER_QUESTION):
        answer = _ask(q, session)
        mint = (answer.data or {}).get("mint")
        if mint and "token_meta" not in (answer.data or {}) and answer.intent in {"holders", "holder_history", "creator_holding", "rug_check", "bubble_map", "holder_graph", "launch_early_buyers", "market", "token_origin", "token_report"}:
            token_meta.identify(answer, mint, prefix=answer.intent not in {"holders", "holder_history"})
    if answer.status == "ok" and (answer.data or answer.evidence or answer.source) and answer.intent not in {"holders", "holder_history"}:
        answer.summary = answer.summary.rstrip() + " The data brought receipts."
    return answer
