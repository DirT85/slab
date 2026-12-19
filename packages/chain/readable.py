"""Short, evidence-grounded holder and transaction text for chat."""
from __future__ import annotations

import hashlib
import re
import time
from decimal import Decimal, InvalidOperation

from . import cache, index, token_meta
from .providers.helius_optional import HeliusOptional, _key, opted_in
from .result import Answer, Evidence, tx_link
from .router import NoProvider

MAX_TX_PER_HOLDER = 3
MAX_RPC_DETAIL_FALLBACK = 5
SIGNATURE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{64,88}$")


def short(address: str | None) -> str:
    return f"{address[:4]}…{address[-4:]}" if address and len(address) > 10 else (address or "unknown")


def amount(value) -> str:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError):
        return "unknown"
    magnitude = abs(number)
    for limit, suffix in ((Decimal("1e9"), "B"), (Decimal("1e6"), "M"), (Decimal("1e3"), "K")):
        if magnitude >= limit:
            scaled = number / limit
            return (f"{scaled:,.0f}" if abs(scaled) >= 1000 else f"{scaled:.3g}") + suffix
    return f"{number:.3g}"


def relative(timestamp: int | float | None, now: float | None = None) -> str:
    if not timestamp:
        return "time unknown"
    delta = max(0, int((time.time() if now is None else now) - timestamp))
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{delta // 60}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    if delta < 172800:
        return "yesterday"
    return f"{delta // 86400}d ago"


def _token_amount(transfer: dict):
    if transfer.get("tokenAmount") is not None:
        return transfer["tokenAmount"]
    if transfer.get("rawTokenAmount") is not None and transfer.get("decimals") is not None:
        return Decimal(str(transfer["rawTokenAmount"])) / (Decimal(10) ** int(transfer["decimals"]))
    return None


def _enhanced(signatures: list[str]) -> dict[str, dict]:
    if not signatures or not opted_in():
        return {}
    digest = hashlib.sha256("|".join(signatures).encode()).hexdigest()
    def fetch():
        provider = HeliusOptional()
        response = provider.http("parseTransactions", "https://mainnet.helius-rpc.com/v1/parsed-events/transactions?api-key=" + _key(),
                                 json={"transactions": signatures, "rawTransaction": "none"})
        rows = response.json()
        if isinstance(rows, dict):
            rows = rows.get("data")
        if not isinstance(rows, list):
            raise ValueError("Helius transaction parser returned no list")
        return rows
    try:
        rows = cache.get_or_fetch(f"readable:parsed-v2:{digest}", 600, fetch, "helius_optional").value
    except Exception:
        return {}
    return {row["signature"]: {**row["parsed"], "signature": row["signature"]}
            for row in rows if isinstance(row, dict) and row.get("signature") in signatures
            and row.get("parserStatus") == "OK" and isinstance(row.get("parsed"), dict)}


def describe_enhanced(tx: dict, wallet: str, mint: str, now: float | None = None,
                      metas: dict | None = None) -> tuple[str, bool] | None:
    metas = metas or {}
    def symbol(address):
        return (metas.get(address) or {}).get("symbol") or ("tokens" if address == mint else f"{short(address)} tokens")
    when = relative(tx.get("timestamp") or tx.get("blockTime"), now)
    if tx.get("transactionStatus") not in (None, "OK"):
        return f"transaction failed · {when}", False
    parsed_summary = tx.get("summary") or {}
    if isinstance(parsed_summary, dict) and parsed_summary.get("type") == "swap":
        protocol = (parsed_summary.get("parsedData") or {}).get("protocol")
        if protocol and isinstance(protocol, str) and protocol.isascii() and protocol.replace("_", "").isalnum():
            return f"swap on {protocol.title()} · {when}", False
        return f"token swap · {when}", False
    transfers = tx.get("tokenTransfers") or []
    outgoing = [t for t in transfers if t.get("fromUserAccount") == wallet]
    incoming = [t for t in transfers if t.get("toUserAccount") == wallet]
    if tx.get("type") == "SWAP":
        swap = (tx.get("events") or {}).get("swap") or {}
        native_out = swap.get("nativeOutput") or {}
        tracked_outgoing = [t for t in outgoing if t.get("mint") == mint]
        if tracked_outgoing and native_out.get("amount") is not None:
            sol = Decimal(str(native_out["amount"])) / Decimal(1_000_000_000)
            return f"sold {amount(sum(Decimal(str(_token_amount(t) or 0)) for t in tracked_outgoing))} {symbol(mint)} for {amount(sol)} SOL · {when}", True
        venue = tx.get("source")
        if venue and venue != "UNKNOWN":
            return f"swap on {venue.title()} · {when}", False
        return f"token swap · {when}", False
    if outgoing:
        t = outgoing[0]
        token = symbol(t.get("mint"))
        return f"sent {amount(_token_amount(t))} {token} to {short(t.get('toUserAccount'))} · {when}", False
    if incoming:
        t = incoming[0]
        token = symbol(t.get("mint"))
        return f"received {amount(_token_amount(t))} {token} from {short(t.get('fromUserAccount'))} · {when}", False
    for transfer in tx.get("nativeTransfers") or []:
        lamports = transfer.get("amount")
        if lamports is None:
            continue
        sol = amount(Decimal(str(lamports)) / Decimal(1_000_000_000))
        if transfer.get("fromUserAccount") == wallet:
            return f"sent {sol} SOL to {short(transfer.get('toUserAccount'))} · {when}", False
        if transfer.get("toUserAccount") == wallet:
            return f"received {sol} SOL from {short(transfer.get('fromUserAccount'))} · {when}", False
    return None


def describe_rpc(signature: str, wallet: str, mint: str, now: float | None = None,
                 metas: dict | None = None) -> tuple[str, bool] | None:
    if not SIGNATURE.fullmatch(signature):
        return None
    try:
        tx, decoded, _ = index.get_tx(signature)
    except (NoProvider, KeyError, ValueError):
        return None
    if not tx or not decoded:
        return None
    changes = [(token, Decimal(delta)) for owner, token, delta in decoded.get("token_changes", []) if owner == wallet]
    if not changes:
        for transfer in decoded.get("transfers", []):
            lamports = transfer.get("lamports")
            if lamports is None:
                continue
            sol = amount(Decimal(str(lamports)) / Decimal(1_000_000_000))
            if transfer.get("source") == wallet:
                return f"sent {sol} SOL to {short(transfer.get('destination'))} · {relative(tx.get('blockTime'), now)}", False
            if transfer.get("destination") == wallet:
                return f"received {sol} SOL from {short(transfer.get('source'))} · {relative(tx.get('blockTime'), now)}", False
        return None
    token, delta = next(((token, delta) for token, delta in changes if token == mint and delta), changes[0])
    if not delta:
        return None
    if metas is not None and token not in metas:
        metas.update(token_meta.token_meta_batch([token], rpc_fallback_limit=0))
    verb = "token balance rose by" if delta > 0 else "token balance fell by"
    token_name = ((metas or {}).get(token) or {}).get("symbol") or ("tokens" if token == mint else f"{short(token)} tokens")
    return f"{verb} {amount(abs(delta))} {token_name} · {relative(tx.get('blockTime'), now)}", False


def holder_rows(report: Answer, ranks: list[int], histories: dict[int, Answer] | None = None,
                now: float | None = None) -> Answer:
    """Format top accounts and up to three verified events each. One enhanced batch per question."""
    histories = histories or {}
    holders = (report.data or {}).get("holders") or []
    rows = []
    signatures = []
    for rank in ranks:
        if rank < 1 or rank > len(holders):
            continue
        h = holders[rank - 1]
        owner = h.get("owner")
        history = histories.get(rank)
        txs = ((history.data or {}).get("transactions") or [])[:MAX_TX_PER_HOLDER] if history else []
        signatures.extend(tx["signature"] for tx in txs if tx.get("signature"))
        rows.append({"rank": rank, "address": owner or h.get("token_account"), "owner": owner,
                     "pct": h.get("pct"), "balance": h.get("amount"), "label": None,
                     "signatures": txs, "transactions": []})
    enhanced = _enhanced(signatures)
    mint = (report.data or {}).get("mint", "")
    transfer_mints = [t.get("mint") for tx in enhanced.values() for t in tx.get("tokenTransfers") or [] if t.get("mint")]
    metas = token_meta.token_meta_batch(([mint] if mint else []) + transfer_mints, rpc_fallback_limit=1)
    fallback_left = MAX_RPC_DETAIL_FALLBACK
    rpc_described = False
    sold_recent = set()
    for row in rows:
        used_fallback = False
        for tx in row.pop("signatures"):
            sig = tx.get("signature")
            if not sig:
                continue
            parsed = describe_enhanced(enhanced[sig], row["owner"], mint, now, metas) if sig in enhanced and row["owner"] else None
            if parsed is None and fallback_left and not used_fallback and row["owner"]:
                fallback_left -= 1
                used_fallback = True
                parsed = describe_rpc(sig, row["owner"], mint, now, metas)
                rpc_described = rpc_described or parsed is not None
            if parsed is None:
                continue
            description, sold = parsed
            row["transactions"].append({"text": description, "signature": sig, "link": tx_link(sig)})
            if sold and (now or time.time()) - (enhanced.get(sig) or {}).get("timestamp", 0) < 86400:
                sold_recent.add(row["rank"])
    pct = sum((h.get("pct") or 0) for h in [holders[r - 1] for r in ranks if 0 < r <= len(holders)])
    out = Answer(report.question, "holder_history" if histories else "holders", report.status,
                 f"Top {len(rows)} {token_meta.label(mint, metas.get(mint))} token accounts hold {pct:.2f}% of supply" +
                 (f" · {len(sold_recent)} sold in the last day. The charts got a workout."
                  if sold_recent else ". That's a lot of eggs in a few baskets."),
                 source=list(report.source) + (["Helius parsed events"] if enhanced else []) +
                        (["solana_rpc getTransaction jsonParsed"] if rpc_described else []),
                 evidence=list(report.evidence), coverage=report.coverage,
                 limitations=list(report.limitations), data={"mint": mint, "token_meta": metas.get(mint), "holders": holders, "holder_rows": rows})
    out.facts = [f"#{row['rank']} {short(row['address'])} · {row['pct']:.2f}% · {amount(row['balance'])} {((metas.get(mint) or {}).get('symbol') or 'tokens')}"
                 + (f" · {row['label']}" if row["label"] else "") for row in rows]
    for row in rows:
        for tx in row["transactions"][:1]:
            out.evidence.append(Evidence("tx", tx["signature"], tx["link"], f"holder #{row['rank']} recent transaction"))
    if histories and not any(row["transactions"] for row in rows):
        out.status = "incomplete"
        out.summary += " Recent activity could not be decoded within the lookup budget."
    return out


def telegram_text(answer: Answer) -> str:
    """Compact plain text; one explorer link per holder's newest decoded transaction."""
    rows = (answer.data or {}).get("holder_rows") or []
    if not rows:
        return answer.summary
    lines = [answer.summary]
    for row in rows:
        lines.append(f"#{row['rank']} {short(row['address'])} · {row['pct']:.2f}% · {amount(row['balance'])} tokens"
                     + (f" · {row['label']}" if row.get("label") else ""))
        for i, tx in enumerate(row["transactions"][:MAX_TX_PER_HOLDER]):
            lines.append("  " + tx["text"] + (f" · {tx['link']}" if i == 0 else ""))
    return "\n".join(lines)
