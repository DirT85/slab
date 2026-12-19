"""Recorded-style tool answers keep follow-up tests offline."""
from packages.chain import ask, context
from packages.chain.result import Answer
from packages.chain.router import NoProvider, Router, question_rpc_budget
import pytest

MINT = "So11111111111111111111111111111111111111112"
WALLET = "11111111111111111111111111111111"


def report(mint, question=""):
    holders = [{"owner": f"owner{i}", "token_account": f"account{i}", "pct": 10.0 / i}
               for i in range(1, 21)]
    return Answer(question, "token_report", "ok", "recorded report", data={"holders": holders})


def test_context_expiry_and_cap():
    context._subjects.clear()
    context.remember("ttl", mint=MINT, now=100)
    assert context.get("ttl", now=100 + context.TTL - 1).mint == MINT
    assert context.get("ttl", now=100 + context.TTL).mint is None
    for i in range(context.MAX_SESSIONS + 1):
        context.remember(f"session{i}", wallet=WALLET, now=200)
    assert len(context._subjects) == context.MAX_SESSIONS
    assert context.get("session0", now=3000).wallet is None


def test_followup_and_ranked_holders(monkeypatch):
    context._subjects.clear()
    monkeypatch.setattr(ask.forensics, "token_report", report)
    context.remember("chat", mint=MINT)
    assert ask.classify("show top 5 holders", "chat") == ("holders", MINT)
    a = ask.ask("show top 5 holders", "chat")
    assert a.intent == "holders" and len(a.facts) == 5
    assert context.get("chat").holders[2]["owner"] == "owner3"
    assert ask.ask("show holders").status == "unavailable"


def test_compound_call_cap(monkeypatch):
    context._subjects.clear()
    calls = []
    monkeypatch.setattr(ask.forensics, "token_report", lambda *args: (calls.append("holders"), report(*args))[1])
    monkeypatch.setattr(ask.forensics, "wallet_history", lambda owner, q, limit=20:
                        (calls.append((owner, limit)), Answer(q, "wallet_history", "ok", "recorded history",
                                                       data={"transactions": [{"signature": "recorded"}]}))[1])
    context.remember("chat", mint=MINT)
    a = ask.ask("top 99 holders and their recent transactions", "chat")
    assert a.intent == "holder_history"
    assert len(calls) == 6 and all(call[1] == 5 for call in calls[1:])
    calls.clear()
    a = ask.ask("holder #3 recent transactions", "chat")
    assert len(calls) == 2 and a.data["histories"][0]["owner"] == "owner3"


def test_coverage_routes_without_live_calls():
    context._subjects.clear()
    context.remember("chat", mint=MINT, wallet=WALLET)
    expected = {
        "what percent do top 10 holders have?": "holders",
        "who made it?": "token_origin",
        "is the dev still holding?": "creator_holding",
        "mint and freeze authority status": "token_report",
        "price, liquidity, market cap, 24h volume": "market",
        "any early buyers or snipers?": "launch_early_buyers",
        "are holders connected by the same funder?": "holder_graph",
        "show a bubble map": "bubble_map",
        "where did this wallet get its first SOL?": "funding_source",
        "biggest holdings?": "wallet_holdings",
        "is it safe?": "rug_check",
        "network TPS": "network_activity",
        "solana volume today": "dex_volume",
    }
    for question, intent in expected.items():
        assert ask.classify(question, "chat")[0] == intent, question


def test_voice_only_when_tool_has_data(monkeypatch):
    monkeypatch.setattr(ask, "_ask", lambda q, session=None: Answer(q, "market", "unavailable", "Source failed"))
    assert ask.ask("price").summary == "Source failed"
    monkeypatch.setattr(ask, "_ask", lambda q, session=None: Answer(q, "market", "ok", "Price from tool", data={"price": 1}))
    assert ask.ask("price").summary.count("receipts") == 1


def test_rpc_question_cap(monkeypatch):
    router = Router(rpc_providers=[])
    calls = []
    monkeypatch.setattr(router, "_upstream_call", lambda method, params: (calls.append(method), ({}, "fixture"))[1])
    with question_rpc_budget(3):
        for _ in range(3):
            router.rpc_call("fixtureMethod", [])
        with pytest.raises(NoProvider, match="cap"):
            router.rpc_call("fixtureMethod", [])
    assert calls == ["fixtureMethod"] * 3


def test_creator_balance_and_wallet_holdings_from_recorded_rpc(monkeypatch):
    creator = "Creator11111111111111111111111111111111111"
    monkeypatch.setattr(ask.forensics, "token_origin", lambda *args, **kwargs:
                        Answer("", "token_origin", "ok", "recorded", data={"creator": creator}))

    class RecordedRouter:
        def rpc_call(self, method, params):
            assert method == "getTokenAccountsByOwner"
            return {"value": [{"account": {"data": {"parsed": {"info": {
                "mint": MINT, "tokenAmount": {"uiAmountString": "12.5"}}}}}}]}, "recorded_rpc"

    monkeypatch.setattr("packages.chain.router.get_router", lambda: RecordedRouter())
    context._subjects.clear()
    context.remember("chat", mint=MINT, wallet=WALLET)
    holding = ask.ask("is the creator still holding?", "chat")
    assert holding.status == "ok" and holding.data["creator_current_balance"] == 12.5
    wallet = ask.ask("what are this wallet's biggest holdings?", "chat")
    assert wallet.data["holdings"] == [(MINT, 12.5)]


def test_launch_feed_helius_scans_are_rate_capped():
    from packages.chain import live_launches as ll
    ll._helius_feed.update(last=0.0, day="", count=0)
    t = 1_800_000_000.0
    assert ll._helius_feed_ok(t) and not ll._helius_feed_ok(t + 60) and ll._helius_feed_ok(t + 301)
    ll._helius_feed.update(count=ll.HELIUS_FEED_DAILY_SCANS)
    assert not ll._helius_feed_ok(t + 10_000)
