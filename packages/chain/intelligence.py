"""Shared, bounded blockchain intelligence for API, Telegram and neural chat routing.

Observed token accounts and first-SOL funding links are facts. Shared funding is
only a relationship clue; it never establishes common control or human identity.
"""
from __future__ import annotations

import time
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from . import cache, forensics, graph, helius_credits, index, store
from .result import Answer, Evidence, account_link, tx_link
from .router import NoProvider, get_router, use_router

BUBBLE_HOLDERS = 30
BUBBLE_ACCOUNT_PAGE = 250  # one DAS page; further pages require a new explicit investigation
BUBBLE_TRACE_WALLETS = 4
BUBBLE_RPC_CAP = 24
WALLET_TX_CAP = 8


class _ReadCap:
    def __init__(self, router, cap=BUBBLE_RPC_CAP):
        self.router, self.cap, self.calls = router, cap, 0
        self.market = router.market

    def rpc_call(self, method, params=None):
        if self.calls >= self.cap:
            raise NoProvider(f"investigation routed-RPC cap reached ({self.cap})")
        self.calls += 1
        return self.router.rpc_call(method, params)


def _decimal(value) -> Decimal | None:
    try:
        n = Decimal(str(value))
        return n if n.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _helius_accounts(mint: str, decimals: int) -> tuple[list[dict], dict]:
    """At most one Helius page. The response is a sample when more pages exist."""
    try:
        result, provider = get_router().rpc_call("getTokenAccounts", {
            "mint": mint, "page": 1, "limit": BUBBLE_ACCOUNT_PAGE, "displayOptions": {}})
    except NoProvider as exc:
        return [], {"source": "unavailable", "reason": str(exc)[:150], "complete": False, "pages": 0}
    raw = (result or {}).get("token_accounts") or []
    rows = []
    for item in raw:
        owner, address = item.get("owner"), item.get("address")
        amount = _decimal(item.get("amount"))
        if owner and address and amount is not None and amount > 0:
            rows.append({"owner": owner, "token_account": address,
                         "amount": amount / (Decimal(10) ** decimals), "source": provider})
    total = (result or {}).get("total")
    # A full page is not evidence of a complete holder census. Some Helius
    # responses report the current page size in `total`.
    complete = len(raw) < BUBBLE_ACCOUNT_PAGE and (not isinstance(total, int) or total <= len(raw))
    return rows, {"source": provider, "accounts_returned": len(raw), "api_total_field": total,
                  "complete": complete, "pages": 1,
                  "reason": "one page only; more token accounts may exist" if not complete else ""}


def _holder_rows(report: Answer, extra: list[dict]) -> list[dict]:
    by_account = {}
    for h in (report.data or {}).get("holders") or []:
        amount = _decimal(h.get("amount"))
        if amount is not None and amount > 0:
            by_account[h["token_account"]] = {"owner": h.get("owner"), "token_account": h["token_account"],
                                               "amount": amount, "source": "largest-accounts RPC"}
    for h in extra:
        if h["token_account"] in by_account:
            by_account[h["token_account"]]["owner"] = h["owner"]
        else:
            by_account[h["token_account"]] = h
    return sorted(by_account.values(), key=lambda h: h["amount"], reverse=True)


def _build_bubble(mint: str) -> Answer:
    a = Answer(f"Bubble map for {mint}", "bubble_map", "incomplete", "",
               metric_definition="Largest visible token accounts and observed first plain-SOL funding transfers.",
               source=["local chain index", "native Solana RPC", "Helius getTokenAccounts when available"],
               verification="on-chain evidence", evidence=[Evidence("account", mint, account_link(mint), "mint")],
               limitations=["A shared SOL funder does not establish common ownership or coordinated trading.",
                            "One Helius token-account page is sampled; this is not a full holder census.",
                            "An account may belong to a pool, exchange, program or service; such accounts are not automatically attributed to people."])
    cap = _ReadCap(get_router())
    with helius_credits.investigation(f"bubble:{mint}"), use_router(cap):
        try:
            kind = forensics.account_kind(mint)
        except NoProvider as exc:
            kind = {}
            a.limitations.append(f"Mint lookup unavailable: {str(exc)[:120]}")
        if kind.get("kind") != "mint":
            a.status = "unavailable"
            a.summary = "Mint account unavailable; no bubble map can be verified."
            a.data = {"mint": mint, "nodes": [], "edges": [], "clusters": [],
                      "coverage": {"reason": "mint unavailable", "routed_rpc_calls": cap.calls}}
            return a
        try:
            report = forensics.token_report(mint)
        except (NoProvider, ValueError, KeyError, TypeError) as exc:
            report = Answer("", "token_report", "incomplete", "", data={})
            a.limitations.append(f"Token snapshot unavailable: {str(exc)[:120]}")
        supply = _decimal((report.data or {}).get("supply"))
        decimals = int((report.data or {}).get("decimals") or (kind.get("parsed") or {}).get("decimals") or 0)
        extra, helius_coverage = _helius_accounts(mint, decimals)
        rows = _holder_rows(report, extra)
        if not rows:
            a.status = "unavailable"
            a.summary = "Holder accounts unavailable from the current providers."
            a.data = {"mint": mint, "nodes": [], "edges": [], "clusters": [],
                      "coverage": {"holder_accounts": 0, "helius": helius_coverage,
                                   "routed_rpc_calls": cap.calls}}
            return a
        # Group token accounts by owner; unknown owners stay separate and do not
        # become inferred wallets. This avoids counting a wallet twice.
        aggregate: dict[str, dict] = {}
        for h in rows:
            owner = h.get("owner") or h["token_account"]
            slot = aggregate.setdefault(owner, {"owner": h.get("owner"), "amount": Decimal(0), "accounts": []})
            slot["amount"] += h["amount"]
            slot["accounts"].append(h["token_account"])
        selected = sorted(aggregate.values(), key=lambda h: h["amount"], reverse=True)[:BUBBLE_HOLDERS]
        nodes = [{"id": mint, "kind": "mint", "label": mint[:8] + "…", "size": 24,
                  "facts": [f"Mint address; {len(rows)} visible token accounts."], "link": account_link(mint)}]
        edges, evidence = [], list(a.evidence)
        for h in selected:
            owner = h["owner"] or h["accounts"][0]
            pct = float(h["amount"] / supply * 100) if supply and supply > 0 else None
            nodes.append({"id": owner, "kind": "holder" if h["owner"] else "token_account",
                          "label": owner[:7] + "…", "size": 8 + min(24, (pct or 0) ** 0.5 * 3),
                          "pct": pct, "amount": str(h["amount"]), "token_accounts": h["accounts"],
                          "facts": [f"{len(h['accounts'])} visible token account(s); {pct:.2f}% of supply." if pct is not None
                                    else f"{len(h['accounts'])} visible token account(s); supply unavailable."],
                          "link": account_link(owner)})
            ev = Evidence("account", h["accounts"][0], account_link(h["accounts"][0]), "token account")
            edges.append({"source": mint, "target": owner, "kind": "holds", "pct": pct,
                          "amount": str(h["amount"]), "evidence": ev.__dict__})
            evidence.append(ev)
        owners = [h["owner"] for h in selected[:8] if h["owner"]]
        try:
            graph._trace_some(owners, BUBBLE_TRACE_WALLETS)
        except (NoProvider, ValueError, KeyError, TypeError) as exc:
            a.limitations.append(f"Funding trace paused: {str(exc)[:120]}")
        traces = {owner: graph._local_trace(owner) for owner in owners}
        groups = defaultdict(list)
        for owner, trace in traces.items():
            if trace.get("state") == "traced" and trace.get("funder"):
                groups[trace["funder"]].append(owner)
        clusters = []
        for funder, members in sorted(groups.items()):
            if funder not in {n["id"] for n in nodes}:
                nodes.append({"id": funder, "kind": "funder", "label": funder[:7] + "…", "size": 9,
                              "facts": ["Observed first plain-SOL funder of a selected holder wallet."],
                              "link": account_link(funder)})
            for owner in members:
                trace = traces[owner]
                ev = Evidence("tx", trace["signature"], tx_link(trace["signature"]), "first SOL transfer")
                edges.append({"source": funder, "target": owner, "kind": "funded", "sol": trace.get("sol"),
                              "evidence": ev.__dict__})
                evidence.append(ev)
            if len(members) > 1:
                cluster_id = f"cluster-{len(clusters) + 1}"
                clusters.append({"id": cluster_id, "funder": funder, "wallets": members,
                                 "relationship": "shared first plain-SOL funder; ownership unverified"})
                for node in nodes:
                    if node["id"] in members:
                        node["cluster"] = cluster_id
        try:
            origin = forensics.token_origin(mint, scan_limit=1)
        except (NoProvider, ValueError, KeyError, TypeError):
            origin = None
        creator = (origin.data or {}).get("creator") if origin and origin.status == "ok" and any(
            fact.startswith("Mint initialized") for fact in origin.facts) else None
        if creator:
            existing = next((n for n in nodes if n["id"] == creator), None)
            if existing:
                existing["creation_fee_payer"] = True
            else:
                nodes.append({"id": creator, "kind": "creator", "label": creator[:7] + "…", "size": 10,
                              "facts": ["Paid the fee for the verified mint initialization transaction."],
                              "link": account_link(creator)})
            tx_ev = next((e for e in origin.evidence if e.kind == "tx"), None)
            if tx_ev:
                edges.append({"source": creator, "target": mint, "kind": "creation_fee_payer",
                              "evidence": tx_ev.__dict__})
                evidence.append(tx_ev)
        creator_associations = []
        if creator:
            for h in selected:
                if h["owner"] == creator:
                    creator_associations.append({"kind": "current_holder", "wallet": creator,
                        "line": "Mint creation fee payer is also a currently visible holder wallet.",
                        "evidence": account_link(h["accounts"][0])})
            for edge in edges:
                if edge["kind"] == "funded" and edge["source"] == creator:
                    creator_associations.append({"kind": "first_sol_funder", "wallet": edge["target"],
                        "line": "Mint creation fee payer sent the first observed plain SOL funding to a selected holder.",
                        "evidence": edge["evidence"]["link"]})
        known_largest = (report.data or {}).get("holders") or []
        top10 = sum((_decimal(h.get("amount")) or Decimal(0) for h in known_largest[:10]), Decimal(0))
        if len(known_largest) >= 10:
            concentration_source = "largest-accounts RPC"
        elif helius_coverage.get("complete") and extra:
            top10 = sum((h["amount"] for h in rows[:10]), Decimal(0))
            concentration_source = "complete Helius page"
        else:
            concentration_source = "unavailable"
        top10_pct = float(top10 / supply * 100) if supply and supply > 0 and concentration_source != "unavailable" else None
        sample_top10 = sum((h["amount"] for h in selected[:10]), Decimal(0))
        sample_top10_pct = float(sample_top10 / supply * 100) if supply and supply > 0 else None
        traced = sum(t.get("state") in ("traced", "no_transfer", "no_history") for t in traces.values())
        coverage = {"token_accounts_visible": len(rows), "owners_visible": len(aggregate),
                    "holders_shown": len(selected), "top10_pct": top10_pct,
                    "concentration_source": concentration_source,
                    "sample_top10_pct": sample_top10_pct,
                    "holder_census_complete": bool(helius_coverage.get("complete")),
                    "helius": helius_coverage, "funding_wallets_selected": len(owners),
                    "funding_wallets_traced": traced, "creator_verified": bool(creator),
                    "routed_rpc_calls": cap.calls, "routed_rpc_cap": BUBBLE_RPC_CAP}
        indicators = []
        if top10_pct is not None:
            status = "risk" if top10_pct >= 70 else "caution" if top10_pct >= 40 else "ok"
            indicators.append({"name": "holder_concentration", "status": status,
                               "line": f"Largest ten token accounts hold {top10_pct:.2f}% of supply.",
                               "evidence": [account_link(h["token_account"]) for h in known_largest[:5]]
                               or [account_link(h["token_account"]) for h in rows[:5]]})
        else:
            indicators.append({"name": "holder_concentration", "status": "unknown",
                               "line": "True top-ten concentration unavailable from the bounded holder sample.",
                               "evidence": [account_link(mint)]})
        for cluster in clusters:
            indicators.append({"name": "shared_first_sol_funder", "status": "caution",
                               "line": f"{len(cluster['wallets'])} selected wallets share a first plain-SOL funder; common control is unverified.",
                               "evidence": [e["evidence"]["link"] for e in edges
                                            if e["kind"] == "funded" and e["source"] == cluster["funder"]]})
        for relation in creator_associations:
            indicators.append({"name": "creator_association", "status": "caution",
                               "line": relation["line"] + " This is an observed address relationship, not proof of control.",
                               "evidence": [relation["evidence"]]})
        a.data = {"mint": mint, "nodes": nodes, "edges": edges, "clusters": clusters,
                  "holders": [{"owner": h["owner"], "amount": str(h["amount"]),
                               "pct": float(h["amount"] / supply * 100) if supply and supply > 0 else None}
                              for h in selected], "creator": creator,
                  "creator_associations": creator_associations, "indicators": indicators,
                  "coverage": coverage}
        a.evidence = list({e.link: e for e in evidence}.values())[:35]
        a.coverage = (f"{len(rows)} visible token accounts, {len(aggregate)} owners; "
                      f"{traced}/{len(owners)} selected funding histories traced; "
                      + ("one-page holder sample" if not helius_coverage.get("complete") else "one-page holder response"))
        a.summary = (f"{len(selected)} holder bubbles; "
                     + (f"largest 10 token accounts hold {top10_pct:.1f}% of supply; " if top10_pct is not None else "true top-10 concentration unavailable; ")
                     + f"{len(clusters)} shared first-SOL funding group(s).")
        a.status = "ok" if helius_coverage.get("complete") and traced == len(owners) and creator and top10_pct is not None else "incomplete"
        a.facts = [f"Mint program: {kind.get('program')}; creation fee payer: {creator or 'unverified'}.",
                   f"Largest ten token accounts: {top10_pct:.2f}% of current supply." if top10_pct is not None
                   else "True top-ten concentration unavailable; shown holders are a bounded sample."]
        if clusters:
            a.hypotheses.append("Selected wallets share a first plain-SOL funder. Exchanges and services can create the same pattern; common control is unverified.")
        return a


def bubble_map(mint: str) -> Answer:
    from .token_meta import identify
    try:
        cached = cache.get_or_fetch(f"bubble:v2:{mint}", 180, lambda: _build_bubble(mint).to_dict(), "chain_intelligence")
        answer = Answer.from_dict(cached.value)
        answer.cached = cached.cached
        answer.stale = cached.stale
        return identify(answer, mint)
    except Exception as exc:
        return identify(Answer(f"Bubble map for {mint}", "bubble_map", "unavailable",
                      "Holder relationship map unavailable from current providers.",
                      limitations=[str(exc)[:120]], evidence=[Evidence("account", mint, account_link(mint))],
                      data={"mint": mint, "nodes": [], "edges": [], "clusters": [], "coverage": {"reason": "source unavailable"}}), mint)


def wallet_relationships(address: str) -> Answer:
    """Index up to eight recent verified transactions and show counterparties."""
    a = Answer(f"Wallet relationships for {address}", "wallet_relationships", "incomplete", "",
               metric_definition="Plain SOL transfers involving this address in up to eight recent transactions.",
               source=["local chain index", "native Solana RPC", "Helius fallback"],
               verification="on-chain evidence", evidence=[Evidence("account", address, account_link(address))],
               limitations=["Recent transactions are a bounded sample, not full wallet history.",
                            "A transfer relationship does not establish common ownership."])
    with helius_credits.investigation(f"wallet:{address}"), use_router(_ReadCap(get_router(), WALLET_TX_CAP + 2)):
        try:
            sigs, _ = index.signatures(address, limit=WALLET_TX_CAP)
        except NoProvider as exc:
            sigs = []
            a.limitations.append(f"Signature history unavailable: {str(exc)[:120]}")
        for s in sigs[:WALLET_TX_CAP]:
            try:
                index.get_tx(s["signature"])
            except (NoProvider, ValueError, KeyError, TypeError):
                a.limitations.append("Some transaction details could not be indexed.")
                break
    c = store.conn()
    rows = c.execute("SELECT source,destination,lamports,signature,block_time FROM sol_transfers WHERE "
                     "source=? OR destination=? ORDER BY block_time DESC LIMIT 40", (address, address)).fetchall()
    groups = defaultdict(list)
    for source, destination, lamports, signature, when in rows:
        other = destination if source == address else source
        if other and other != address:
            groups[other].append((source, destination, lamports, signature, when))
    nodes = [{"id": address, "kind": "wallet", "label": address[:8] + "…", "link": account_link(address), "size": 18}]
    edges = []
    for other, transfers in list(sorted(groups.items(), key=lambda x: len(x[1]), reverse=True))[:20]:
        nodes.append({"id": other, "kind": "counterparty", "label": other[:8] + "…", "link": account_link(other), "size": 9})
        for source, destination, lamports, signature, when in transfers[:3]:
            ev = Evidence("tx", signature, tx_link(signature), "plain SOL transfer")
            edges.append({"source": source, "target": destination, "kind": "sol_transfer",
                          "lamports": lamports, "time": when, "evidence": ev.__dict__})
            a.evidence.append(ev)
    a.data = {"wallet": address, "nodes": nodes, "edges": edges,
              "counterparties": len(groups), "transactions_sampled": len(sigs),
              "indexed_transactions_with_transfers": len({r[3] for r in rows})}
    a.coverage = f"{len(sigs)} recent signatures inspected; {len(rows)} locally indexed plain SOL transfers involving wallet"
    a.summary = f"{len(groups)} observed SOL-transfer counterparty wallet(s) in the bounded local history."
    a.status = "ok" if sigs and len(sigs) < WALLET_TX_CAP else "incomplete"
    return a
