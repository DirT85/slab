"""Compact, emoji-rich token card for Telegram (HTML parse mode), built only from data already fetched.

Inputs: the rug-check answer dict, the cached DexScreener pairs and token metadata. Nothing here calls
the network; missing data shows as "?" instead of being guessed. Fits a 1024-char photo caption.
"""
from __future__ import annotations

import html
import re
import time

SUB = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")


class Html(str):
    """Marker: send with Telegram parse_mode=HTML."""


def esc(value) -> str:
    return html.escape(str(value), quote=False)


def money(v) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "?"
    for div, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= div:
            return f"${v / div:.1f}{suf}".replace(".0" + suf, suf)
    return f"${v:,.0f}"


def price(v) -> str:
    """$0.0₄1803 style for tiny prices (count of zeros as a subscript)."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "?"
    if v <= 0:
        return "?"
    if v >= 1:
        return f"${v:,.4g}" if v < 1000 else f"${v:,.0f}"
    s = f"{v:.12f}".split(".")[1]
    zeros = len(s) - len(s.lstrip("0"))
    digits = s.lstrip("0")[:4].rstrip("0") or "0"
    if zeros < 4:
        return "$" + f"{v:.{zeros + 4}f}".rstrip("0").rstrip(".")
    return f"$0.0{str(zeros).translate(SUB)}{digits}"


def age(ms) -> str:
    if not ms:
        return "?"
    s = max(0, time.time() - float(ms) / 1000)
    for div, suf in ((31_536_000, "y"), (86_400, "d"), (3_600, "h"), (60, "m")):
        if s >= div:
            return f"{int(s // div)}{suf}"
    return "now"


def change(v) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "?"
    return f"{'🟢' if v >= 0 else '🔴'}{v:+.1f}%"


LABELS = {"mint_authority": "mint still on", "freeze_authority": "freeze still on", "top10_share": "top 10 heavy",
          "creator_holdings": "dev holding", "early_shared_funder": "early buyers share a funder",
          "liquidity": "low liquidity", "pair_age": "very new pair"}


def count(v) -> str:
    try:
        v = int(v)
    except (TypeError, ValueError):
        return "?"
    return f"{v / 1000:.1f}K".replace(".0K", "K") if v >= 1000 else str(v)


def short(a: str) -> str:
    return f"{a[:4]}…{a[-4:]}" if a and len(a) > 10 else (a or "?")


def _signals(rug: dict) -> dict:
    return {s.get("name"): s for s in ((rug.get("data") or {}).get("signals") or [])}


def _pct(line: str) -> float | None:
    m = re.search(r"([\d.]+)%", line or "")
    return float(m.group(1)) if m else None


def quip(sig: dict, pair: dict | None) -> str:
    """One line about the data, never about people."""
    st = lambda n: (sig.get(n) or {}).get("status")  # noqa: E731
    top10 = _pct((sig.get("top10_share") or {}).get("line", ""))
    liq = ((pair or {}).get("liquidity") or {}).get("usd")
    created = (pair or {}).get("pairCreatedAt")
    if st("mint_authority") == "risk":
        return "Mint is still switched on — the printer could go brrr. 🖨️"
    if st("freeze_authority") == "risk":
        return "Freeze authority is live — someone can ice wallets. 🧊"
    if liq is not None and liq < 10_000:
        return "Liquidity is paper-thin — one big sell and it's a slip 'n slide. 🛝"
    if top10 is not None and top10 >= 50:
        return "The top 10 hold most of the bag — whale party. 🐋"
    if created and time.time() - created / 1000 < 3600:
        return "Fresh out of the oven — prices move fast this early. 🍞"
    if not pair:
        return "No DEX pair yet — nothing to trade, nothing to chart. 🤷"
    return "Clean on the basics. Still DYOR — this isn't financial advice. 🧠"


def scan_card(mint: str, rug: dict, pair: dict | None, meta: dict | None) -> Html:
    meta = meta or {}
    sig = _signals(rug)
    name = meta.get("name") or ((pair or {}).get("baseToken") or {}).get("name") or "Unknown token"
    symbol = meta.get("symbol") or ((pair or {}).get("baseToken") or {}).get("symbol") or "?"
    ok = lambda n: {"ok": "✅", "risk": "🚨", "caution": "⚠️"}.get((sig.get(n) or {}).get("status"), "❔")  # noqa: E731
    lines = [f"💊 <b>{esc(name)}</b> [${esc(symbol)}]"]
    if pair:
        pc = pair.get("priceChange") or {}
        vol = pair.get("volume") or {}
        tx = (pair.get("txns") or {}).get("h24") or {}
        mc = pair.get("marketCap") or pair.get("fdv")
        lines += [f"🔗 Solana · {esc(pair.get('dexId') or '?')} · 🕐 {age(pair.get('pairCreatedAt'))}",
                  f"💵 {price(pair.get('priceUsd'))} · 💎 MC {money(mc)}",
                  f"📈 1h {change(pc.get('h1'))} · 24h {change(pc.get('h24'))}",
                  f"💧 Liq {money((pair.get('liquidity') or {}).get('usd'))} · 📊 Vol {money(vol.get('h24'))}",
                  f"🔄 {count(tx.get('buys'))} buys · {count(tx.get('sells'))} sells (24h)"]
    else:
        lines.append("🔗 Solana · no DEX pair found yet")
    top10 = _pct((sig.get("top10_share") or {}).get("line", ""))
    dev = _pct((sig.get("creator_holdings") or {}).get("line", ""))
    lines += ["━━━━━━━━━━━━",
              f"🛡 Mint {ok('mint_authority')} · Freeze {ok('freeze_authority')}",
              f"👥 Top 10 hold {f'{top10:.1f}%' if top10 is not None else '?'} {ok('top10_share')}"
              + (f" · 🧑‍💻 Dev {dev:.1f}% {ok('creator_holdings')}" if dev is not None else "")]
    counts = {}
    for s in sig.values():
        counts[s.get("status")] = counts.get(s.get("status"), 0) + 1
    lines.append(f"🧪 SLAB: {counts.get('risk', 0)} 🚨 · {counts.get('caution', 0)} ⚠️ · "
                 f"{counts.get('ok', 0)} ✅ · {counts.get('unknown', 0)} ❔")
    flagged = [f"{'🚨' if s.get('status') == 'risk' else '⚠️'} {esc(LABELS.get(n, str(n).replace('_', ' ')))}"
               for n, s in sig.items() if s.get("status") in ("risk", "caution")]
    if flagged:
        lines.append(" · ".join(flagged[:4]))
    lines += ["━━━━━━━━━━━━", f"<i>{esc(quip(sig, pair))}</i>", f"<code>{esc(mint)}</code>"]
    links = [f'<a href="https://solscan.io/token/{esc(mint)}">Solscan</a>',
             f'<a href="https://birdeye.so/token/{esc(mint)}?chain=solana">Birdeye</a>']
    if pair and pair.get("url"):
        links.insert(0, f'<a href="{esc(pair["url"])}">DEX</a>')
    lines.append(" · ".join(links))
    return Html("\n".join(lines))
