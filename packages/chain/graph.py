"""Bounded, resumable holder funding graph built from cached chain primitives.

Every network read goes through forensics -> index -> router. The local index is
the durable trace state, so repeated calls continue from the last wallet page.
"""
from __future__ import annotations

import threading
from collections import defaultdict
from decimal import Decimal
from types import SimpleNamespace

from . import cache, forensics, store
from .result import Answer, Evidence, account_link, tx_link

MAX_HOLDERS = 20
DIRECT_TRACES_PER_CALL = 2
SECOND_HOP_TRACES_PER_CALL = 1
_trace_lock = threading.Lock()


def _local_trace(address: str) -> dict:
    """Read a previously indexed oldest transaction; never infer funding from a partial walk."""
    c = store.conn()
    row = c.execute("SELECT oldest_sig,reached_start,tx_count,updated_at FROM wallet_sync WHERE address=?", (address,)).fetchone()
    if not row:
        return {"state": "not_started", "reason": "not traced yet"}
    sig, reached, seen, updated = row
    if not reached:
        return {"state": "pending", "seen": seen, "updated_at": updated,
                "reason": f"first transaction not reached after {seen:,} signatures"}
    if not sig:
        return {"state": "no_history", "seen": seen, "updated_at": updated, "reason": "no transactions found"}
    tx = c.execute("SELECT block_time FROM txs WHERE signature=? AND raw IS NOT NULL", (sig,)).fetchone()
    if not tx:
        return {"state": "missing_tx", "seen": seen, "updated_at": updated,
                "reason": "oldest transaction details unavailable from provider"}
    transfer = c.execute("SELECT source,lamports FROM sol_transfers WHERE signature=? AND destination=? "
                         "AND source IS NOT NULL ORDER BY lamports DESC LIMIT 1", (sig, address)).fetchone()
    if not transfer:
        return {"state": "no_transfer", "seen": seen, "updated_at": updated,
                "signature": sig, "block_time": tx[0], "reason": "no plain SOL transfer in first transaction"}
    return {"state": "traced", "seen": seen, "updated_at": updated, "signature": sig,
            "block_time": tx[0], "funder": transfer[0], "lamports": transfer[1],
            "sol": str(Decimal(transfer[1]) / Decimal(1_000_000_000))}


def _pending_order(addresses: list[str]) -> list[str]:
    pending = []
    for address in addresses:
        state = _local_trace(address)
        if state["state"] in ("not_started", "pending", "missing_tx"):
            pending.append((state.get("updated_at", 0) or 0, address))
    return [address for _, address in sorted(pending)]


def _trace_some(addresses: list[str], limit: int) -> list[str]:
    failures = []
    for address in _pending_order(addresses)[:limit]:
        result = forensics.funding_source(address, max_pages=1)
        if result.status == "unavailable":
            failures.append(f"{address}: {result.summary}")
            break  # Respect provider backoff and remaining budget.
        if result.status == "incomplete" and "node returned no details" in result.summary:
            failures.append(f"{address}: oldest transaction details unavailable")
    return failures


def _cluster(holders: list[str], direct: dict[str, dict], parent: dict[str, dict]):
    groups = {h: h for h in holders}

    def root(h):
        while groups[h] != h:
            groups[h] = groups[groups[h]]
            h = groups[h]
        return h

    def union(a, b):
        ra, rb = root(a), root(b)
        if ra != rb:
            groups[max(ra, rb)] = min(ra, rb)

    by_funder = defaultdict(list)
    by_parent = defaultdict(list)
    for holder, trace in direct.items():
        if trace["state"] != "traced":
            continue
        by_funder[trace["funder"]].append(holder)
        upstream = parent.get(trace["funder"], {})
        if upstream.get("state") == "traced":
            by_parent[upstream["funder"]].append(holder)
    for members in [*by_funder.values(), *by_parent.values()]:
        for other in members[1:]:
            union(members[0], other)
    sets = defaultdict(list)
    for h in holders:
        sets[root(h)].append(h)
    clustered = [sorted(members) for members in sets.values() if len(members) > 1]
    clustered.sort(key=lambda g: g[0])
    ids = {h: f"cluster-{i + 1}" for i, members in enumerate(clustered) for h in members}
    return ids, clustered, {k: v for k, v in by_funder.items() if len(v) > 1}, {k: v for k, v in by_parent.items() if len(v) > 1}


def holder_graph(mint: str, max_holders: int = 20) -> Answer:
    """Trace at most two holders and one upstream funder per call; repeat to extend."""
    if not 1 <= max_holders <= MAX_HOLDERS:
        raise ValueError("max_holders must be between 1 and 20")
    # Cache the token snapshot, including a provider's honest incomplete result.
    # Repeated public questions then avoid hammering a disabled holder method.
    snapshot = cache.get_or_fetch(f"holder_graph:token:{mint}", 60,
                                  lambda: forensics.token_report(mint).to_dict(), "solana_rpc")
    token = SimpleNamespace(**snapshot.value)
    token.cached = token.cached or snapshot.cached
    token.stale = token.stale or snapshot.stale
    holders_raw = (token.data or {}).get("holders") or []
    selected = holders_raw[:max_holders]
    a = Answer(question=f"Are this token's holders connected? {mint}", intent="holder_graph",
               status="incomplete", summary="", metric_definition=(
                   "Largest token accounts by current share of supply, and first plain SOL transfer "
                   "into each holder wallet found by walking to its oldest transaction."),
               period="current confirmed token balances; historical first wallet transactions",
               coverage="", source=list(dict.fromkeys([*token.source, "local_index wallet_sync / sol_transfers",
                                                   "solana_rpc getSignaturesForAddress / getTransaction"])),
               observed_at=token.observed_at, verification="on-chain evidence",
               cached=token.cached, stale=token.stale,
               limitations=["Only up to 20 largest token accounts are inspected; this is not all holders.",
                            "An SPL token account may belong to a pool, exchange, launchpad, burn address or service.",
                            "A shared funder does not establish common ownership or coordinated trading."],
               evidence=[Evidence("account", mint, account_link(mint), "token mint")])
    a.data = {"mint": mint, "nodes": [], "edges": [], "clusters": [], "holders": [],
              "coverage": {"selected_token_accounts": len(selected), "unique_owners": 0,
                           "traced": 0, "untraced": 0, "reasons": []}}
    if not selected:
        a.status = "incomplete" if token.status == "incomplete" else "unavailable"
        a.summary = "Largest holders unavailable; no holder relationships can be evaluated." if token.status == "incomplete" else token.summary
        a.limitations.extend(token.limitations)
        a.coverage = "0 holder accounts available; 0 traced"
        return a

    owners = list(dict.fromkeys(h["owner"] for h in selected if h.get("owner")))
    missing_owner = [h["token_account"] for h in selected if not h.get("owner")]
    with _trace_lock:
        failures = _trace_some(owners, DIRECT_TRACES_PER_CALL)
        direct = {h: _local_trace(h) for h in owners}
        funders = list(dict.fromkeys(t["funder"] for t in direct.values() if t["state"] == "traced"))
        # A wallet funding itself adds no useful second-hop relationship.
        upstream = [f for f in funders if f not in owners]
        failures.extend(_trace_some(upstream, SECOND_HOP_TRACES_PER_CALL))
        parent = {f: _local_trace(f) for f in funders}

    cluster_ids, clusters, shared_direct, shared_parent = _cluster(owners, direct, parent)
    nodes = [{"id": mint, "kind": "mint", "label": mint[:8] + "…", "facts": [token.summary],
              "link": account_link(mint)}]
    edges = []
    for holder in owners:
        trace = direct[holder]
        facts = [f"Holder wallet for one or more of the largest token accounts."]
        if trace["state"] == "traced":
            facts.append(f"First plain SOL transfer: {trace['sol']} SOL from {trace['funder']}.")
        else:
            facts.append(f"Funding trace: {trace['reason']}.")
        nodes.append({"id": holder, "kind": "holder", "label": holder[:8] + "…",
                      "cluster": cluster_ids.get(holder), "facts": facts, "link": account_link(holder)})
    for h in selected:
        if not h.get("owner"):
            continue
        evidence = {"kind": "account", "ref": h["token_account"], "link": account_link(h["token_account"])}
        edges.append({"source": mint, "target": h["owner"], "kind": "holds", "pct": h["pct"],
                      "token_account": h["token_account"], "evidence": evidence})
        a.evidence.append(Evidence("account", h["token_account"], evidence["link"], "token account holding share"))
    for holder, trace in direct.items():
        if trace["state"] != "traced":
            continue
        funder = trace["funder"]
        evidence = {"kind": "tx", "ref": trace["signature"], "link": tx_link(trace["signature"])}
        edges.append({"source": funder, "target": holder, "kind": "funded", "sol": trace["sol"],
                      "signature": trace["signature"], "evidence": evidence})
        a.evidence.append(Evidence("tx", trace["signature"], evidence["link"], f"first SOL funding of {holder}"))
        if funder not in owners and funder != mint and not any(n["id"] == funder for n in nodes):
            nodes.append({"id": funder, "kind": "funder", "label": funder[:8] + "…",
                          "facts": [f"First known SOL funder of {holder}."], "link": account_link(funder)})
    for funder, trace in parent.items():
        if trace["state"] != "traced" or funder not in upstream:
            continue
        source = trace["funder"]
        evidence = {"kind": "tx", "ref": trace["signature"], "link": tx_link(trace["signature"])}
        edges.append({"source": source, "target": funder, "kind": "funded", "sol": trace["sol"],
                      "signature": trace["signature"], "evidence": evidence, "hop": 2})
        a.evidence.append(Evidence("tx", trace["signature"], evidence["link"], f"first SOL funding of {funder}"))
        if source not in owners and source != mint and not any(n["id"] == source for n in nodes):
            nodes.append({"id": source, "kind": "funder", "label": source[:8] + "…",
                          "facts": [f"First known SOL funder of {funder}."], "link": account_link(source)})
    for funder, members in shared_direct.items():
        a.facts.append(f"{len(members)} selected holder wallets received their first plain SOL transfer from {funder}.")
    for funder, members in shared_parent.items():
        if len({direct[h]["funder"] for h in members}) > 1:
            a.facts.append(f"Funders of {len(members)} selected holder wallets were first funded by {funder}.")
    if clusters:
        a.hypotheses.append("Shared direct or two-hop funding may indicate a relationship, but exchanges, launchpads and services commonly fund many wallets. It does not establish common ownership or wrongdoing.")
    traced = sum(t["state"] in ("traced", "no_transfer", "no_history") for t in direct.values())
    reasons = [{"owner": h, "reason": direct[h]["reason"]} for h in owners if direct[h]["state"] not in ("traced", "no_transfer", "no_history")]
    reasons += [{"token_account": h, "reason": "owner unavailable from RPC"} for h in missing_owner]
    for failure in failures:
        a.limitations.append(f"Tracing paused: {failure[:180]}")
    a.coverage = (f"{traced}/{len(owners)} unique selected holder wallets traced to their first transaction; "
                  f"{len(missing_owner)} token account owner(s) unresolved; "
                  f"{len(selected)}/{len(holders_raw)} available largest token accounts selected")
    if token.status != "ok":
        a.limitations.extend(token.limitations)
    untraced_upstream = [f for f in upstream if parent[f]["state"] not in ("traced", "no_transfer", "no_history")]
    if untraced_upstream:
        a.limitations.append(f"Second-hop funding not yet resolved for {len(untraced_upstream)} funder(s).")
    a.status = "ok" if token.status == "ok" and traced == len(owners) and not missing_owner and not untraced_upstream else "incomplete"
    a.summary = (f"{len(clusters)} shared-funding cluster(s) among {len(owners)} selected holder wallets; "
                 f"{traced} first-transaction trace(s) complete." if clusters else
                 f"No shared funding path identified among the {traced} traced selected holder wallets.")
    if a.status == "incomplete":
        a.summary += " Coverage is incomplete; repeat to continue bounded tracing."
    a.data = {"mint": mint, "nodes": nodes, "edges": edges,
              "clusters": [{"id": f"cluster-{i + 1}", "holders": members} for i, members in enumerate(clusters)],
              "holders": selected,
              "coverage": {"selected_token_accounts": len(selected), "unique_owners": len(owners),
                           "traced": traced, "untraced": len(owners) - traced + len(missing_owner),
                           "reasons": reasons, "second_hop_pending": len(untraced_upstream)}}
    return a
