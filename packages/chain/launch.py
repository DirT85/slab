"""Bounded, resumable launch timeline from mint transactions and the local index.

Positive token balance deltas are receipt candidates, not proof of purchases.
All network reads flow through index/forensics/cache and the quota-managed router.
"""
from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from decimal import Decimal

from . import cache, forensics, graph, index, store
from .result import Answer, Evidence, account_link, tx_link
from .router import NoProvider, get_router

MAX_FIRST_TX = 150
TX_FETCH_PER_CALL = 12
FUNDING_BUYERS = 20
_lock = threading.Lock()


def _state(mint: str):
    c = store.conn()
    c.execute("CREATE TABLE IF NOT EXISTS launch_scan (mint TEXT PRIMARY KEY, before_sig TEXT, "
              "window_json TEXT NOT NULL, pages INTEGER NOT NULL, done INTEGER NOT NULL, decoded INTEGER NOT NULL)")
    row = c.execute("SELECT before_sig,window_json,pages,done,decoded FROM launch_scan WHERE mint=?", (mint,)).fetchone()
    if row:
        return {"before": row[0], "window": json.loads(row[1]), "pages": row[2], "done": bool(row[3]), "decoded": row[4]}
    return {"before": None, "window": [], "pages": 0, "done": False, "decoded": 0}


def _save(mint: str, state):
    store.conn().execute("INSERT OR REPLACE INTO launch_scan(mint,before_sig,window_json,pages,done,decoded) "
                         "VALUES(?,?,?,?,?,?)", (mint, state["before"], json.dumps(state["window"]),
                                              state["pages"], int(state["done"]), state["decoded"]))


def _oldest_first(mint: str, state: dict, n: int) -> bool:
    """Fast path: Helius returns a mint's FIRST signatures directly (oldest-first, ~10 credits), instead of
    walking back 1,000 at a time from today (a busy token has hundreds of thousands)."""
    if state["done"] and state["window"]:
        return True
    try:
        res, _ = get_router().rpc_call("getTransactionsForAddress", [mint, {
            "transactionDetails": "signatures", "sortOrder": "asc", "limit": min(1000, max(n, 100)),
            "filters": {"status": "succeeded"}}])
    except Exception:  # noqa: BLE001 - Helius off, out of credits, or method unsupported: fall back to the walk
        return False
    rows = (res or {}).get("data") if isinstance(res, dict) else res
    if not rows:
        return False
    page = [{"signature": r["signature"], "slot": r.get("slot"), "blockTime": r.get("blockTime"), "err": r.get("err")}
            for r in rows if isinstance(r, dict) and r.get("signature")]
    state["window"] = list(reversed(page))[-MAX_FIRST_TX:]  # stored newest-first like the walk
    state["done"], state["pages"] = True, state["pages"] + 1
    _save(mint, state)
    return True


def _advance_signatures(mint: str, state: dict):
    if state["done"]:
        return
    page, _ = index.signatures(mint, before=state["before"], limit=1000)
    state["window"] = (state["window"] + page)[-MAX_FIRST_TX:]
    state["pages"] += 1
    state["done"] = len(page) < 1000
    if page:
        state["before"] = page[-1]["signature"]
    _save(mint, state)


def _advance_transactions(mint: str, state: dict, count: int):
    if not state["done"]:
        return "signature scan still in progress"
    ordered = list(reversed(state["window"]))
    for entry in ordered[state["decoded"]:min(state["decoded"] + TX_FETCH_PER_CALL, count)]:
        tx, _, _ = index.get_tx(entry["signature"])
        if tx is None:
            return f"transaction details unavailable for {entry['signature']}"
        state["decoded"] += 1
        _save(mint, state)
    return ""


def _timeline(mint: str, ordered: list[dict], decoded: int, supply: Decimal | None):
    first = {}
    inflows = defaultdict(Decimal)
    exits = defaultdict(list)
    creation_slot = None
    excluded_creation = 0
    for entry in ordered[:decoded]:
        tx, details, _ = index.get_tx(entry["signature"])  # indexed; no repeat RPC
        if not tx or not details:
            continue
        minted_here = mint in forensics._mints_created(tx)
        if minted_here and creation_slot is None:
            creation_slot = tx.get("slot")
        for owner, changed_mint, delta_text in details["token_changes"]:
            if changed_mint != mint or not owner:
                continue
            delta = Decimal(delta_text)
            if delta > 0 and minted_here:
                excluded_creation += 1  # initial mint allocation is not a buy
                continue
            if delta > 0:
                inflows[owner] += delta
            if delta > 0 and owner not in first:
                first[owner] = {"wallet": owner, "slot": tx.get("slot"), "time": tx.get("blockTime"),
                                "amount": str(delta), "pct_of_current_supply": float(delta / supply * 100) if supply else None,
                                "signature": entry["signature"], "flags": []}
            elif delta < 0 and owner in first:
                exits[owner].append({"signature": entry["signature"], "amount": str(-delta),
                                     "slot": tx.get("slot"), "time": tx.get("blockTime")})
    rows = list(first.values())
    for row in rows:
        # Net share of observed receipts within this window, never a current wallet balance.
        received = inflows[row["wallet"]]
        decreases = sum(Decimal(d["amount"]) for d in exits[row["wallet"]])
        row["retained_pct"] = float((received - decreases) * 100 / received) if decreases <= received else None
        if exits[row["wallet"]]:
            row["flags"].append("later decrease")
            row["later_decreases"] = exits[row["wallet"]]
    return rows, creation_slot, excluded_creation


def _signal(kind: str, hypothesis: str, wallets: list[str], signatures: list[str]):
    return {"kind": kind, "hypothesis": hypothesis, "wallets": wallets,
            "evidence": [{"kind": "tx", "ref": sig, "link": tx_link(sig)} for sig in dict.fromkeys(signatures)]}


def early_buyers(mint: str, first_n_tx: int = 150) -> Answer:
    """Advance one mint-signature page, 12 tx decodes and two funding walks per call."""
    if not 1 <= first_n_tx <= MAX_FIRST_TX:
        raise ValueError("first_n_tx must be between 1 and 150")
    a = Answer(question=f"Were early token recipients linked? {mint}", intent="launch_early_buyers", status="incomplete",
               summary="", metric_definition=("First positive owner token-balance deltas after mint creation, "
                   "within the earliest N mint-address transactions. These can include transfers or airdrops; "
                   "they are not confirmed purchases."),
               period="creation through the earliest indexed transaction window; confirmed commitment",
               source=["solana_rpc getSignaturesForAddress", "solana_rpc getTransaction",
                       "solana_rpc getTokenSupply", "local_index wallet_sync / token_changes / sol_transfers"],
               verification="on-chain evidence",
               limitations=["A token balance increase does not prove a market buy; transfers and airdrops also increase balances.",
                            "Initial mint allocations are excluded from buyer candidates.",
                            "Only the first transaction with a positive delta per wallet appears in the timeline.",
                            "Same-slot activity and shared funding do not establish common ownership or wrongdoing."],
               evidence=[Evidence("account", mint, account_link(mint), "mint")])
    a.data = {"mint": mint, "timeline": [], "signals": [], "nodes": [], "edges": [], "coverage": {}}
    with _lock:
        fast = _oldest_first(mint, _state(mint), first_n_tx)
        try:
            walk = ({"oldest_sig": _state(mint)["window"][-1]["signature"], "reached_start": True,
                     "signatures_seen": len(_state(mint)["window"]), "pages_fetched": 1, "source": "helius_optional"}
                    if fast else index.walk_to_oldest(mint, max_pages=1))
        except NoProvider as exc:
            a.summary = "Mint history could not be read within the available provider budget."
            a.limitations.append(str(exc)[:180])
            a.coverage = "creation not reached; 0 transactions decoded; 0 buyers traced"
            a.data["coverage"] = {"creation_reached": False, "mint_signatures_seen": 0,
                                   "transactions_decoded": 0, "buyers": 0, "buyers_traced": 0, "buyers_untraced": 0,
                                   "reason": str(exc)[:180]}
            return a
        if not walk["oldest_sig"]:
            a.status, a.summary = "unavailable", "No transactions found for this mint address."
            a.coverage = "0 mint transactions found"
            a.data["coverage"] = {"creation_reached": False, "mint_signatures_seen": 0,
                                   "transactions_decoded": 0, "buyers": 0, "buyers_traced": 0, "buyers_untraced": 0}
            return a
        if not walk["reached_start"]:
            a.summary = f"Creation not reached after {walk['signatures_seen']:,} mint signatures. Repeat to continue the saved walk."
            a.coverage = f"{walk['signatures_seen']:,} mint signatures walked; creation not reached; 0 early transactions decoded"
            a.data["coverage"] = {"creation_reached": False, "mint_signatures_seen": walk["signatures_seen"],
                                   "transactions_decoded": 0, "buyers": 0, "buyers_traced": 0, "buyers_untraced": 0}
            a.evidence.append(Evidence("tx", walk["oldest_sig"], tx_link(walk["oldest_sig"]), "oldest reached so far"))
            return a
        state = _state(mint)
        reason = ""
        try:
            _advance_signatures(mint, state)
            reason = _advance_transactions(mint, state, first_n_tx)
        except NoProvider as exc:
            reason = str(exc)[:180]
        ordered = list(reversed(state["window"]))[:first_n_tx] if state["done"] else []
        if not ordered:
            a.summary = "Creation reached, but the chronological transaction window is still being collected."
            a.coverage = (f"{walk['signatures_seen']:,} mint signatures walked; "
                          f"{state['pages']} signature page(s) scanned; 0 early transactions decoded")
            a.data["coverage"] = {"creation_reached": True, "mint_signatures_seen": walk["signatures_seen"],
                                   "signature_pages": state["pages"], "transactions_decoded": 0,
                                   "buyers": 0, "buyers_traced": 0, "buyers_untraced": 0, "reason": reason}
            if reason:
                a.limitations.append(f"Tracing paused: {reason}")
            return a
        try:
            supply_c = cache.get_or_fetch(f"launch:supply:{mint}", 120,
                lambda: get_router().rpc_call("getTokenSupply", [mint])[0]["value"]["uiAmountString"], "solana_rpc")
            supply = Decimal(supply_c.value)
            a.cached = supply_c.cached
            a.stale = supply_c.stale
            a.observed_at = supply_c.stored_at
        except NoProvider as exc:
            supply = None
            reason = reason or f"current supply unavailable: {exc}"
        decoded = min(state["decoded"], len(ordered))
        rows, creation_slot, excluded = _timeline(mint, ordered, decoded, supply)
        creator = None
        creator_confirmed = False
        if decoded:
            try:
                origin_c = cache.get_or_fetch(f"launch:origin:{mint}", 60,
                    lambda: forensics.token_origin(mint, scan_limit=1).to_dict(), "solana_rpc")
                creator_confirmed = any(fact.startswith("Mint initialized") for fact in origin_c.value.get("facts", []))
                creator = (origin_c.value.get("data") or {}).get("creator") if creator_confirmed else None
                a.cached = a.cached and origin_c.cached
                a.stale = a.stale or origin_c.stale
            except NoProvider as exc:
                reason = reason or f"creator lookup unavailable: {exc}"
        eligible = [r["wallet"] for r in rows[:FUNDING_BUYERS]]
        trace_failures = graph._trace_some(eligible, graph.DIRECT_TRACES_PER_CALL)
        direct = {wallet: graph._local_trace(wallet) for wallet in eligible}
        for failure in trace_failures:
            a.limitations.append(f"Funding trace paused: {failure[:180]}")
        groups = defaultdict(list)
        for wallet, trace in direct.items():
            if trace["state"] == "traced":
                groups[trace["funder"]].append(wallet)
        clusters = [{"funder": funder, "wallets": members} for funder, members in groups.items() if len(members) > 1]
        cluster_ids = {wallet: f"cluster-{i + 1}" for i, group in enumerate(clusters) for wallet in group["wallets"]}
        signals = []
        by_slot = defaultdict(list)
        for row in rows:
            by_slot[row["slot"]].append(row)
            if creation_slot is not None and row["slot"] == creation_slot:
                row["flags"].append("creation slot")
            if row["wallet"] in cluster_ids:
                row["flags"].append("shared funder")
            if creator and direct.get(row["wallet"], {}).get("funder") == creator:
                row["flags"].append("creator funded")
        for slot, members in by_slot.items():
            if slot is not None and len(members) > 1:
                for row in members:
                    row["flags"].append("same slot")
                signals.append(_signal("same_slot", f"{len(members)} distinct wallets first received tokens in slot {slot}"
                    + (" (the mint's first slot)" if slot == creation_slot else "")
                    + ". This timing may be coordinated, but it can also arise from ordinary launch activity.",
                    [r["wallet"] for r in members], [r["signature"] for r in members]))
        for group in clusters:
            members = group["wallets"]
            signals.append(_signal("shared_funder", f"{len(members)} early recipient wallets had their first plain SOL transfer from {group['funder']}. Shared funding is a relationship clue, not proof of common ownership; exchanges and launchpads often fund many wallets.",
                members, [direct[w]["signature"] for w in members]))
        creator_funded = [r for r in rows if creator and direct.get(r["wallet"], {}).get("funder") == creator]
        if creator_funded:
            signals.append(_signal("creator_funded", f"{len(creator_funded)} early recipient wallet(s) had their first plain SOL transfer from the mint's creation fee payer {creator}. This does not establish control of those wallets.",
                [r["wallet"] for r in creator_funded], [direct[r["wallet"]]["signature"] for r in creator_funded]))
        if supply and rows:
            pct = float(sum(Decimal(r["amount"]) for r in rows) / supply * 100)
            signals.append(_signal("concentration", f"The first observed increase for each of {len(rows)} early recipient wallets totals {pct:.4f}% of current supply. This is a partial window, not all holders or net ownership.",
                [r["wallet"] for r in rows], [r["signature"] for r in rows]))
        exited = [r for r in rows if r.get("later_decreases")]
        if exited:
            signals.append(_signal("early_exit", f"{len(exited)} early recipient wallet(s) had a later token balance decrease within this window. A decrease may be a sale or a transfer.",
                [r["wallet"] for r in exited], [d["signature"] for r in exited for d in r["later_decreases"]]))
        nodes = [{"id": mint, "kind": "mint", "label": mint[:8] + "…", "facts": ["Mint address."], "link": account_link(mint)}]
        edges = []
        for row in rows:
            wallet = row["wallet"]
            nodes.append({"id": wallet, "kind": "holder", "label": wallet[:8] + "…", "cluster": cluster_ids.get(wallet),
                          "facts": [f"First observed increase: {row['amount']} tokens in slot {row['slot']}."] +
                                   ([f"Current-supply share of that increase: {row['pct_of_current_supply']:.4f}%."] if row["pct_of_current_supply"] is not None else []),
                          "link": account_link(wallet)})
            evidence = {"kind": "tx", "ref": row["signature"], "link": tx_link(row["signature"])}
            edges.append({"source": mint, "target": wallet, "kind": "received", "amount": row["amount"],
                          "pct": row["pct_of_current_supply"], "signature": row["signature"], "evidence": evidence})
            a.evidence.append(Evidence("tx", row["signature"], evidence["link"], f"first token increase of {wallet}"))
        for wallet, trace in direct.items():
            if trace["state"] != "traced":
                continue
            funder = trace["funder"]
            if funder != mint and not any(n["id"] == funder for n in nodes):
                nodes.append({"id": funder, "kind": "funder", "label": funder[:8] + "…",
                              "facts": ["First plain SOL funder of an early recipient wallet."], "link": account_link(funder)})
            evidence = {"kind": "tx", "ref": trace["signature"], "link": tx_link(trace["signature"])}
            edges.append({"source": funder, "target": wallet, "kind": "funded", "sol": trace["sol"],
                          "signature": trace["signature"], "evidence": evidence})
            a.evidence.append(Evidence("tx", trace["signature"], evidence["link"], f"first SOL funding of {wallet}"))
        for signal in signals:
            a.hypotheses.append(signal["hypothesis"])
            for evidence in signal["evidence"]:
                if not any(e.ref == evidence["ref"] for e in a.evidence):
                    a.evidence.append(Evidence("tx", evidence["ref"], evidence["link"], signal["kind"]))
        traced = sum(t["state"] in ("traced", "no_transfer", "no_history") for t in direct.values())
        not_traced = [{"wallet": wallet, "reason": direct[wallet]["reason"]} for wallet in eligible
                      if direct[wallet]["state"] not in ("traced", "no_transfer", "no_history")]
        not_traced += [{"wallet": wallet, "reason": "beyond bounded first-20 funding lookup"} for wallet in [r["wallet"] for r in rows[FUNDING_BUYERS:]]]
        target = len(ordered)
        complete = (decoded == target and not not_traced and supply is not None and creator_confirmed)
        a.status = "ok" if complete else "incomplete"
        a.coverage = (f"oldest mint transaction reached after {walk['signatures_seen']:,} signatures; "
                      f"first {decoded}/{target} of requested {first_n_tx} mint transactions decoded; "
                      f"{traced}/{len(rows)} early recipient wallets resolved at their first transaction; "
                      f"{len(not_traced)} not traced")
        a.summary = (f"{len(rows)} distinct early recipient wallet(s) in the first {decoded} decoded mint transactions; "
                     f"{len(signals)} evidence-linked launch signal(s).")
        if rows:
            first = rows[0]
            same = sum(1 for r in rows if r.get("slot") == first.get("slot")) - 1
            when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(first["time"])) if first.get("time") else "launch"
            a.summary = (f"First wallet to receive tokens: {first['wallet']} ({when})"
                         + (f", in the same block as {same} other wallet(s), so the order inside that block isn't meaningful" if same else "")
                         + ". " + a.summary)
        if a.status == "incomplete":
            a.summary += " Coverage is incomplete; repeat to continue bounded tracing."
        if reason:
            a.limitations.append(f"Tracing paused: {reason[:180]}")
        if not state["done"] or decoded < target:
            a.limitations.append("The transaction window is still being indexed; later changes and early exits may be missed.")
        if decoded and creation_slot is None:
            a.limitations.append("Creation slot could not be determined from decoded transaction details.")
        if decoded and not creator_confirmed:
            a.limitations.append("Mint initialization and creation fee payer have not been verified yet.")
        if excluded:
            a.facts.append(f"Excluded {excluded} positive balance change(s) in mint initialization transactions.")
        if creator:
            a.facts.append(f"Mint creation fee payer: {creator} (not necessarily the token's beneficial owner).")
        a.data = {"mint": mint, "timeline": rows, "signals": signals, "nodes": nodes, "edges": edges,
                  "creator": creator, "creation_slot": creation_slot, "supply_current": str(supply) if supply is not None else None,
                  "coverage": {"creation_reached": True, "mint_signatures_seen": walk["signatures_seen"],
                               "signature_pages": state["pages"], "window_transactions": target,
                               "transactions_decoded": decoded, "buyers": len(rows),
                               "buyers_traced": traced, "buyers_untraced": len(not_traced),
                               "untraced_reasons": not_traced, "reason": reason}}
        return a
