import re
import time

from packages.chain import card


def test_number_formatting():
    assert card.price(0.000001807) == "$0.0₅1807"
    assert card.price(0.0123) == "$0.0123"
    assert card.price(1.5) == "$1.5"
    assert card.money(159_000_000) == "$159M" and card.money(190_100) == "$190.1K"
    assert card.change(-4.8) == "🔴-4.8%" and card.change(None) == "?"


def _rug(**status):
    lines = {"top10_share": "Top 10 hold 62.0% of supply", "creator_holdings": "Creator holds 3.0%"}
    return {"data": {"signals": [{"name": n, "status": s, "line": lines.get(n, "")} for n, s in status.items()]}}


def test_card_fits_caption_escapes_and_quips_about_data():
    pair = {"dexId": "raydium", "pairCreatedAt": (time.time() - 7200) * 1000, "priceUsd": "0.0001",
            "priceChange": {"h1": 2, "h24": -10}, "marketCap": 50_000, "liquidity": {"usd": 5_000},
            "volume": {"h24": 9_000}, "txns": {"h24": {"buys": 10, "sells": 4}}, "url": "https://dexscreener.com/solana/x"}
    c = card.scan_card("M" * 44, _rug(mint_authority="ok", freeze_authority="ok", top10_share="risk", creator_holdings="ok"),
                       pair, {"name": "<b>evil</b>", "symbol": "EV&L"})
    assert isinstance(c, card.Html) and "&lt;b&gt;evil" in c and "EV&amp;L" in c
    assert len(re.sub(r"<[^>]+>", "", c)) < 1024
    assert "slip 'n slide" in c  # thin liquidity beats other quips
    assert "Dev 3.0%" in c and "Top 10 hold 62.0%" in c


def test_card_without_pair_or_meta_never_invents():
    c = card.scan_card("M" * 44, _rug(mint_authority="risk"), None, None)
    assert "Unknown token" in c and "no DEX pair" in c and "printer" in c and "MC" not in c


def test_card_names_what_was_flagged():
    c = card.scan_card("M" * 44, _rug(liquidity="risk", pair_age="caution", mint_authority="ok"), None, None)
    assert "🚨 low liquidity" in c and "⚠️ very new pair" in c
    assert card.count(17815) == "17.8K" and card.count(14000) == "14K" and card.count(None) == "?"
