"""Recorded transaction shapes; no upstream calls."""
from packages.chain import readable
from packages.chain import forensics
from packages.chain.result import Answer
from types import SimpleNamespace

MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
OWNER = "51yZyDSnec4xnUv7XLRVYcDyV4x3wUtzrDcRaYbmQU5j"
OTHER = "4xLpwxgYuPwPvtQjE94RLS4WZ4aD8NJYYKr2AJk99Qdg"
SIG = "5" * 64
NOW = 1_800_000_000


def test_holder_format_and_relative_time(monkeypatch):
    monkeypatch.setattr(readable, "_enhanced", lambda signatures: {})
    monkeypatch.setattr(readable.token_meta, "token_meta_batch", lambda mints, **kwargs: {MINT: {"name": "Bonk", "symbol": "BONK", "image": None, "decimals": 5, "source": "fixture"}})
    report = Answer("top holder", "token_report", "ok", "old summary", source=["recorded RPC"],
                    data={"mint": MINT, "holders": [{"owner": OWNER, "amount": "2500000000", "pct": 31.25}]})
    result = readable.holder_rows(report, [1], now=NOW)
    assert result.facts == ["#1 51yZ…QU5j · 31.25% · 2.50B BONK"]
    assert "eggs" in result.summary
    assert readable.relative(NOW - 7200, NOW) == "2h ago"
    assert readable.relative(NOW - 90000, NOW) == "yesterday"
    assert result.data["holder_rows"][0]["label"] is None


def test_enhanced_swap_and_transfer_words():
    sold = {"timestamp": NOW - 7200, "type": "SWAP", "source": "JUPITER",
            "tokenTransfers": [{"mint": MINT, "fromUserAccount": OWNER, "toUserAccount": OTHER, "tokenAmount": 2100000000}],
            "events": {"swap": {"nativeOutput": {"amount": "3400000000"}}}}
    assert readable.describe_enhanced(sold, OWNER, MINT, NOW) == ("sold 2.10B tokens for 3.4 SOL · 2h ago", True)
    received = {"timestamp": NOW - 90000, "type": "TRANSFER", "tokenTransfers": [
        {"mint": MINT, "fromUserAccount": OTHER, "toUserAccount": OWNER, "tokenAmount": 500000000}]}
    assert readable.describe_enhanced(received, OWNER, MINT, NOW) == (
        "received 500M tokens from 4xLp…9Qdg · yesterday", False)
    assert readable.describe_enhanced({"timestamp": NOW, "type": "SWAP", "source": "JUPITER"}, OWNER, MINT, NOW) == (
        "swap on Jupiter · just now", False)
    assert readable.describe_enhanced(sold, OWNER, MINT, NOW, {MINT: {"symbol": "BONK"}}) == (
        "sold 2.10B BONK for 3.4 SOL · 2h ago", True)


def test_rpc_fallback_stays_conservative(monkeypatch):
    raw = {"blockTime": NOW - 120}
    decoded = {"token_changes": [(OWNER, MINT, "-1200000000")]}
    monkeypatch.setattr(readable.index, "get_tx", lambda signature: (raw, decoded, "recorded_rpc"))
    assert readable.describe_rpc(SIG, OWNER, MINT, NOW) == ("token balance fell by 1.20B tokens · 2m ago", False)
    assert readable.describe_rpc("bad signature", OWNER, MINT, NOW) is None
    decoded = {"token_changes": [], "transfers": [{"source": OTHER, "destination": OWNER, "lamports": 500000000}]}
    assert readable.describe_rpc(SIG, OWNER, MINT, NOW) == ("received 0.5 SOL from 4xLp…9Qdg · 2m ago", False)


def test_enhanced_non_subject_transfer():
    tx = {"timestamp": NOW - 120, "type": "TRANSFER", "tokenTransfers": [
        {"mint": "So11111111111111111111111111111111111111112", "fromUserAccount": OTHER,
         "toUserAccount": OWNER, "tokenAmount": 2.5}]}
    assert readable.describe_enhanced(tx, OWNER, MINT, NOW) == (
        "received 2.5 So11…1112 tokens from 4xLp…9Qdg · 2m ago", False)
    parsed_tx = {"blockTime": NOW - 120, "transactionStatus": "OK", "tokenTransfers": [
        {"mint": MINT, "fromUserAccount": OTHER, "toUserAccount": OWNER,
         "rawTokenAmount": "500000000", "decimals": 6}]}
    assert readable.describe_enhanced(parsed_tx, OWNER, MINT, NOW) == (
        "received 500 tokens from 4xLp…9Qdg · 2m ago", False)


def test_parsed_events_batch_shape(monkeypatch):
    monkeypatch.setattr(readable, "opted_in", lambda: True)
    monkeypatch.setattr(readable, "_key", lambda: "fixture-key")

    class FixtureProvider:
        def http(self, method, url, **kwargs):
            assert method == "parseTransactions"
            assert "/v1/parsed-events/transactions" in url
            assert kwargs["json"]["transactions"] == [SIG]
            return SimpleNamespace(json=lambda: [{"signature": SIG, "parserStatus": "OK",
                                                   "parsed": {"blockTime": NOW, "summary": {"type": "swap",
                                                                                          "parsedData": {"protocol": "jupiter"}}}}])

    monkeypatch.setattr(readable, "HeliusOptional", FixtureProvider)
    monkeypatch.setattr(readable.cache, "get_or_fetch", lambda key, ttl, fetch, source: SimpleNamespace(value=fetch()))
    parsed = readable._enhanced([SIG])
    assert readable.describe_enhanced(parsed[SIG], OWNER, MINT, NOW) == ("swap on Jupiter · just now", False)


def test_compound_rows_link_newest_only(monkeypatch):
    monkeypatch.setattr(readable, "_enhanced", lambda signatures: {
        sig: {"signature": sig, "timestamp": NOW - (i + 1) * 3600, "type": "TRANSFER",
              "tokenTransfers": [{"mint": MINT, "fromUserAccount": OTHER, "toUserAccount": OWNER, "tokenAmount": 1000}]}
        for i, sig in enumerate(signatures)})
    report = Answer("holder history", "token_report", "ok", "", source=["recorded RPC"],
                    data={"mint": MINT, "holders": [{"owner": OWNER, "amount": "10000", "pct": 5.0}]})
    history = Answer("", "wallet_history", "ok", "", data={"transactions": [
        {"signature": char * 64} for char in "5678"]})
    result = readable.holder_rows(report, [1], {1: history}, NOW)
    row = result.data["holder_rows"][0]
    assert len(row["transactions"]) == 3
    text = readable.telegram_text(result)
    assert text.count("https://solscan.io/tx/") == 1
    assert "51yZ…QU5j" in text


def test_busy_creator_reply_is_plain_and_resumable(monkeypatch):
    monkeypatch.setattr(forensics, "walk_to_oldest", lambda mint, max_pages=3:
                        {"oldest_sig": SIG, "reached_start": False, "signatures_seen": 3000})
    answer = forensics.token_origin(MINT)
    assert answer.status == "incomplete"
    assert "couldn't reach its birth" in answer.summary
    assert "Ask again" not in answer.summary
    assert "3,000" in answer.coverage
