"""Bounded, evidence-linked token signals. No token verdict or wallet identity inference.

At most 16 routed RPC calls and one DexScreener call per check. Cached reads do
not consume the cap. Existing launch/index work is resumed in later checks.
"""
from __future__ import annotations

import time
from decimal import Decimal, InvalidOperation

from . import cache, forensics, launch
from .result import Answer, Evidence, account_link
from .router import NoProvider, get_router, use_router

RPC_CAP = 16
MARKET_CAP = 1
THRESHOLDS = {
    "top10_caution_pct": 40, "top10_risk_pct": 70,
    "creator_caution_pct": 10, "creator_risk_pct": 25,
    "shared_funder_risk_wallets": 3,  # two is caution
    "liquidity_risk_usd": 10_000, "liquidity_caution_usd": 50_000,
    "age_risk_hours": 2, "age_caution_hours": 24,
}


class _MarketLimit:
    def __init__(self, market, counts):
        self._market, self._counts = market, counts

    def token_pairs(self, mint):
        if self._counts["market"] >= MARKET_CAP:
            raise NoProvider("market call cap reached")
        self._counts["market"] += 1
        return self._market.token_pairs(mint)


class _BoundedRouter:
    def __init__(self, router):
        self._router = router
        self.counts = {"rpc": 0, "market": 0}
        self.market = _MarketLimit(router.market, self.counts)

    def rpc_call(self, method, params=None):
        if self.counts["rpc"] >= RPC_CAP:
            raise NoProvider(f"rug check RPC call cap reached ({RPC_CAP})")
        self.counts["rpc"] += 1
        return self._router.rpc_call(method, params)


def _signal(name: str, status: str, line: str, evidence: list[Evidence] | None = None) -> dict:
    return {"name": name, "status": status, "line": line,
            "evidence": [e.__dict__ for e in (evidence or [])]}


def _number(value) -> Decimal | None:
    try:
        n = Decimal(str(value))
        return n if n.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _creator_holdings(creator: str, mint: str, supply: Decimal | None) -> tuple[str, str, list[Evidence]]:
    try:
        c = cache.get_or_fetch(f"rug:owner:{creator}:{mint}", 120,
            lambda: get_router().rpc_call("getTokenAccountsByOwner", [creator, {"mint": mint},
                {"encoding": "jsonParsed", "commitment": "confirmed"}])[0], "solana_rpc")
        accounts = (c.value or {}).get("value") or []
        total = sum((_number((x.get("account") or {}).get("data", {}).get("parsed", {}).get("info", {})
                    .get("tokenAmount", {}).get("amount")) or Decimal(0)) for x in accounts)
        decimals = next((int(x["account"]["data"]["parsed"]["info"]["tokenAmount"]["decimals"])
                         for x in accounts if (x.get("account") or {}).get("data", {}).get("parsed")), None)
        if decimals is None and total:
            return "unknown", "Creator balance could not be decoded.", []
        ui = total / (10 ** (decimals or 0))
        pct = ui / supply * 100 if supply and supply > 0 else None
        links = [Evidence("account", x["pubkey"], account_link(x["pubkey"]), "creator token account")
                 for x in accounts[:3] if x.get("pubkey")]
        line = f"Creation fee payer currently holds {ui:,.6f} tokens" + (f" ({pct:.2f}% of supply)." if pct is not None else ".")
        status = ("risk" if pct is not None and pct >= THRESHOLDS["creator_risk_pct"] else
                  "caution" if pct is not None and pct >= THRESHOLDS["creator_caution_pct"] else "ok")
        return status, line, links
    except (NoProvider, KeyError, TypeError, ValueError) as exc:
        return "unknown", f"Creator balance unavailable: {str(exc)[:100]}", []


def _extensions(kind: dict, mint_evidence: list[Evidence]) -> list[dict]:
    names = [("transfer_fee", "transfer fee", ("transferfee",)),
             ("permanent_delegate", "permanent delegate", ("permanentdelegate",)),
             ("transfer_hook", "transfer hook", ("transferhook",))]
    if kind.get("kind") != "mint":
        return [_signal(key, "unknown", "Mint account unavailable.") for key, _, _ in names]
    if kind.get("program") != "Token-2022":
        return [_signal(key, "ok", f"No {label} extension in the classic SPL Token program.", mint_evidence)
                for key, label, _ in names]
    raw = (kind.get("parsed") or {}).get("extensions")
    if raw is None:
        return [_signal(key, "unknown", f"Token-2022 {label} data was not returned by RPC.", mint_evidence)
                for key, label, _ in names]
    found = {"".join(ch for ch in str(x.get("extension") or x.get("type") or "").lower() if ch.isalnum()): x
             for x in raw if isinstance(x, dict)}
    out = []
    for key, label, aliases in names:
        ext = next((v for k, v in found.items() if any(a in k for a in aliases)), None)
        if ext is None:
            out.append(_signal(key, "ok", f"No {label} extension reported.", mint_evidence))
            continue
        state = ext.get("state") or ext
        if key == "transfer_fee":
            fee = state.get("newerTransferFee") or state.get("transferFee") or {}
            bps = _number(fee.get("transferFeeBasisPoints") or state.get("transferFeeBasisPoints"))
            status = "risk" if bps and bps > 0 else "caution"
            line = f"Transfer fee extension is configured" + (f" at {bps} basis points." if bps is not None else "; rate could not be read.")
        elif key == "permanent_delegate":
            active = state.get("delegate") or state.get("permanentDelegate")
            status = "risk" if active else "caution"
            line = "Permanent delegate extension " + ("has an active delegate." if active else "is present; delegate state is unclear.")
        else:
            active = state.get("programId") or state.get("transferHookProgramId")
            status = "risk" if active else "caution"
            line = "Transfer hook extension " + ("has an active program." if active else "is present; program state is unclear.")
        out.append(_signal(key, status, line, mint_evidence))
    return out


def rug_check(mint: str, question: str = "", quick: bool = False) -> Answer:
    q = question or f"Check token {mint}"
    a = Answer(q, "rug_check", "incomplete", "", source=["Solana RPC", "DexScreener"],
               verification="on-chain evidence and third-party market data",
               limitations=[f"At most {RPC_CAP} routed RPC calls and {MARKET_CAP} market call per check; cached reads may reduce actual calls.",
                            "Funding links and balances do not establish wallet control or a person's identity.",
                            "Pool or program token accounts are excluded only when directly identifiable; other accounts may remain."],
               evidence=[Evidence("account", mint, account_link(mint), "mint")])
    signals = []
    budget = _BoundedRouter(get_router())
    with use_router(budget):
        try:
            kind = forensics.account_kind(mint)
        except NoProvider:
            kind = {}
        mint_ev = [Evidence("account", mint, account_link(mint), "mint")]
        if kind.get("kind") != "mint":
            a.status = "unavailable"
            a.summary = "Mint account unavailable; signals could not be measured."
            names = ("mint_authority", "freeze_authority", "top10_share", "creator_holdings",
                     "early_shared_funder", "liquidity", "pair_age", "transfer_fee",
                     "permanent_delegate", "transfer_hook")
            a.data = {"mint": mint, "signals": [_signal(name, "unknown", "Mint account unavailable or address is not a mint.", mint_ev)
                                                   for name in names],
                      "calls": budget.counts, "caps": {"rpc": RPC_CAP, "market": MARKET_CAP}}
            from .token_meta import identify
            return identify(a, mint)
        info = kind.get("parsed") or {}
        ma, fa = info.get("mintAuthority"), info.get("freezeAuthority")
        signals.append(_signal("mint_authority", "risk" if ma else "ok",
                               "Mint authority is active; more supply can be issued." if ma else "Mint authority is revoked.", mint_ev))
        signals.append(_signal("freeze_authority", "risk" if fa else "ok",
                               "Freeze authority is active; token accounts can be frozen." if fa else "Freeze authority is revoked.", mint_ev))
        signals.extend(_extensions(kind, mint_ev))
        try:
            market = forensics.market(mint)
        except (NoProvider, KeyError, TypeError, ValueError):
            market = None
        pair = ((market.data or {}).get("pairs") or [None])[0] if market and market.status == "ok" else None
        market_ev = market.evidence[:1] if market and market.evidence else [
            Evidence("api", mint, f"https://dexscreener.com/solana/{mint}", "market lookup")]
        try:
            report = forensics.token_report(mint)
        except (NoProvider, KeyError, TypeError, ValueError):
            report = None
        holders = (report.data.get("holders") or []) if report else []
        supply = _number(report.data.get("supply")) if report else None
        pct = None
        if holders and supply and supply > 0:
            # Pair addresses are the only pool accounts identifiable from this bounded public snapshot.
            excluded = {p.get("pair") for p in ((market.data or {}).get("pairs") or []) if p.get("pair")} if market else set()
            visible = [h for h in holders if h.get("token_account") not in excluded and h.get("owner") not in excluded]
            selected = visible[:10]
            excluded_count = len(holders) - len(visible)
            pct = sum((_number(h.get("amount")) or Decimal(0)) for h in selected) / supply * 100
            status = "risk" if pct >= THRESHOLDS["top10_risk_pct"] else "caution" if pct >= THRESHOLDS["top10_caution_pct"] else "ok"
            signals.append(_signal("top10_share", status,
                f"Top {len(selected)} visible token accounts hold {pct:.2f}% of supply; {excluded_count} known pair account(s) excluded. Other pools/program accounts may remain.",
                [Evidence("account", h["token_account"], account_link(h["token_account"]), "large token account") for h in selected[:5]]))
        else:
            signals.append(_signal("top10_share", "unknown", "Largest token accounts unavailable; public RPC may not serve this method without an opted-in provider.", mint_ev))
        if quick:
            a.limitations.append("Creator balances and early funding paths require the full check.")
        else:
            try:
                origin = forensics.token_origin(mint, scan_limit=1)
            except (NoProvider, KeyError, TypeError, ValueError):
                origin = None
            creator = (origin.data or {}).get("creator") if origin and origin.status == "ok" and any(
                f.startswith("Mint initialized") for f in origin.facts) else None
            if creator:
                h_status, h_line, h_evidence = _creator_holdings(creator, mint, supply)
                signals.append(_signal("creator_holdings", h_status,
                    f"Mint creation fee payer: {creator}. {h_line}", list(origin.evidence[:2]) + h_evidence))
            else:
                signals.append(_signal("creator_holdings", "unknown", "Mint creation fee payer or current balance could not be verified.",
                                       list(origin.evidence[:1]) if origin else mint_ev))
            try:
                early = launch.early_buyers(mint, first_n_tx=12)
            except (NoProvider, KeyError, TypeError, ValueError):
                early = None
            shared = [s for s in ((early.data or {}).get("signals") or []) if s.get("kind") == "shared_funder"] if early else []
            wallets = max((len(s.get("wallets") or []) for s in shared), default=0)
            early_ev = [Evidence(**e) for s in shared for e in s.get("evidence", []) if isinstance(e, dict)]
            if wallets >= 2:
                status = "risk" if wallets >= THRESHOLDS["shared_funder_risk_wallets"] else "caution"
                line = f"{wallets} early recipient wallets share a first plain-SOL funder; this does not establish common control."
            elif early and early.status == "ok":
                status, line = "ok", "No shared first-SOL funder found among the bounded early recipients."
            else:
                status, line = "unknown", "Early recipient funding comparison is incomplete or unavailable."
            signals.append(_signal("early_shared_funder", status, line, early_ev or (early.evidence[:1] if early and early.evidence else mint_ev)))
        liq = _number(pair.get("liquidity_usd")) if pair else None
        age = ((time.time() * 1000 - pair["created"]) / 3.6e6) if pair and isinstance(pair.get("created"), (int, float)) else None
        if liq is None:
            signals.append(_signal("liquidity", "unknown", "DEX liquidity unavailable from DexScreener.", market_ev))
        else:
            status = "risk" if liq < THRESHOLDS["liquidity_risk_usd"] else "caution" if liq < THRESHOLDS["liquidity_caution_usd"] else "ok"
            signals.append(_signal("liquidity", status, f"Most liquid reported pair has ${liq:,.0f} in liquidity (DexScreener).", market_ev))
        if age is None or age < 0:
            signals.append(_signal("pair_age", "unknown", "DEX pair creation time unavailable from DexScreener.", market_ev))
        else:
            status = "risk" if age < THRESHOLDS["age_risk_hours"] else "caution" if age < THRESHOLDS["age_caution_hours"] else "ok"
            signals.append(_signal("pair_age", status, f"Most liquid reported pair is {age:.1f} hours old (DexScreener).", market_ev))
    risk = sum(s["status"] == "risk" for s in signals)
    caution = sum(s["status"] == "caution" for s in signals)
    unknown = sum(s["status"] == "unknown" for s in signals)
    a.summary = f"{risk} risk signals, {caution} caution signals" + (f", {unknown} unknown." if unknown else ".")
    a.status = "incomplete" if unknown else "ok"
    a.facts = [s["line"] for s in signals if s["status"] != "unknown"]
    a.evidence += [Evidence(**e) for s in signals for e in s["evidence"] if e["link"] not in {x.link for x in a.evidence}]
    a.data = {"mint": mint, "signals": signals, "calls": budget.counts, "caps": {"rpc": RPC_CAP, "market": MARKET_CAP},
              "thresholds": THRESHOLDS, "top10_pct": float(pct) if pct is not None else None,
              "pair": pair if pair and pair.get("base_mint") in (None, mint) else None}
    from .token_meta import identify
    with use_router(budget):
        return identify(a, mint)
