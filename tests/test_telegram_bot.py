"""Telegram bot tests use fake API responses and never contact Telegram or the model."""
from __future__ import annotations

import io
import json
import logging
import time
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.telegram import bot as tg
from packages.chain import cache, rugcheck
from packages.chain.result import Answer

MINT = "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"


class FakeAPI:
    def __init__(self):
        self.sent = []
        self.photos = []

    def call(self, method, **payload):
        if method == "getMe":
            return {"id": 123, "username": "slab_test_bot"}
        if method == "sendMessage":
            self.sent.append(payload)
            return {"message_id": 999}
        if method == "getUpdates":
            return []
        raise AssertionError(method)

    def send_photo(self, chat_id, photo, caption, reply_to_message_id=None):
        self.photos.append({"chat_id": chat_id, "photo": photo, "caption": caption,
                            "reply_to_message_id": reply_to_message_id})


def message(text, *, chat_id=1, chat_type="group", date=None, sender_bot=False, reply=False):
    row = {"message_id": 88, "date": int(date if date is not None else time.time()), "text": text,
           "chat": {"id": chat_id, "type": chat_type}, "from": {"id": 4, "is_bot": sender_bot}}
    if reply:
        row["reply_to_message"] = {"from": {"id": 123, "is_bot": True}}
    return {"update_id": 1, "message": row}


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "chain.db"))
    cache.clear_memory()
    api = FakeAPI()
    now = [1_800_000_000.0]
    bot = tg.Bot(api, clock=lambda: now[0])
    bot.identify()
    scans = []
    def scan(mint):
        scans.append(mint)
        return Answer("scan", "rug_check", "ok", "1 risk signals, 0 caution signals.",
                      data={"signals": [{"name": "mint_authority", "status": "risk", "line": "Mint authority is active."}]})
    monkeypatch.setattr(rugcheck, "rug_check", scan)
    monkeypatch.setattr(bot, "_scan_photo", lambda mint: None)
    import packages.chain.router as chain_router  # the card must not reach DexScreener/Helius in tests
    monkeypatch.setattr(chain_router, "get_router", lambda: type("R", (), {"market": type("M", (), {"token_pairs": staticmethod(lambda m: [])})()})())
    monkeypatch.setattr(tg.token_meta, "token_meta", lambda m: {})
    return bot, api, now, scans


def test_address_and_scan_command_use_cached_scorecard(setup):
    bot, api, now, scans = setup
    bot.handle(message(MINT, date=now[0]))
    assert scans == [MINT]
    assert "🛡 Mint 🚨" in api.sent[-1]["text"] and api.sent[-1].get("parse_mode") == "HTML"
    assert f"https://solscan.io/token/{MINT}" in api.sent[-1]["text"]
    now[0] += 3
    bot.handle(message(f"/scan@slab_test_bot {MINT}", date=now[0]))
    assert scans == [MINT]  # five-minute cache
    assert len(api.sent) == 2
    now[0] += 3
    bot.handle(message(f"/scan@another_bot {MINT}", date=now[0]))
    assert len(api.sent) == 2


def test_scan_and_chat_scan_send_valid_photo(setup, monkeypatch):
    bot, api, now, _ = setup
    photo = b"\x89PNG\r\n\x1a\nfixture"
    monkeypatch.setattr(bot, "_scan_photo", lambda mint: photo)
    bot.handle(message(f"/scan {MINT}", date=now[0]))
    assert api.photos[-1]["photo"] == photo
    assert "🧪 SLAB: 1 🚨" in api.photos[-1]["caption"]
    now[0] += 3
    monkeypatch.setattr(tg.chain_ask, "ask", lambda *a: Answer("", "rug_check", "ok", "BONK scan summary", data={"token_meta": {"image": "https://example.org/token.png"}}))
    monkeypatch.setattr(tg.token_meta, "image_bytes", lambda url: photo)
    bot.handle(message(f"is {MINT} safe?", date=now[0], chat_type="private"))
    assert api.photos[-1]["photo"] == photo
    assert "BONK scan summary" in api.photos[-1]["caption"]


def test_scan_format_is_compact_and_keeps_link():
    answer = {"summary": "3 risk signals, 2 caution signals.", "data": {"signals": [
        {"name": f"signal_{i}", "status": status, "line": "Long details " * 100}
        for i, status in enumerate(("ok", "caution", "risk", "unknown") * 20)]}}
    text = tg.format_scan(MINT, answer)
    assert len(text) <= 4096
    assert text.endswith(f"https://solscan.io/token/{MINT}")
    assert all(emoji in text for emoji in ("✅", "⚠️", "🔴", "❔"))


def test_mention_reply_dm_route_to_model_and_group_chatter_ignored(setup, monkeypatch):
    bot, api, now, _ = setup
    questions = []
    monkeypatch.setattr(bot, "_model", lambda q: questions.append(q) or "🧠 SLAB (learning) hello")
    bot.handle(message("hello everyone", date=now[0]))
    assert not api.sent
    bot.handle(message("@slab_test_bot tell me a story", date=now[0]))
    assert questions == ["tell me a story"]
    assert api.sent[-1]["text"].startswith("🧠 SLAB (learning)")
    now[0] += 3
    bot.handle(message("another story", date=now[0], reply=True))
    now[0] += 3
    bot.handle(message("private story", date=now[0], chat_id=2, chat_type="private"))
    assert questions == ["tell me a story", "another story", "private story"]


def test_commands_and_chain_chat_path(setup, monkeypatch):
    bot, api, now, _ = setup
    bot.handle(message("/help", date=now[0]))
    assert "/bubble" in api.sent[-1]["text"]
    now[0] += 3
    bot.handle(message("/start", date=now[0], chat_id=2, chat_type="private"))
    assert api.sent[-1]["text"] == tg.HELP
    now[0] += 3
    from packages.chain import ask
    monkeypatch.setattr(ask, "ask", lambda q, session=None: Answer(q, "network_activity", "ok", "Measured network activity."))
    bot.handle(message("@slab_test_bot how busy is Solana right now?", date=now[0]))
    assert api.sent[-1]["text"] == "Measured network activity."


def test_old_messages_other_bots_and_invalid_mints(setup):
    bot, api, now, scans = setup
    bot.handle(message(MINT, date=now[0] - 10))
    bot.handle(message(MINT, date=now[0], sender_bot=True))
    assert not api.sent and not scans
    bot.handle(message("/scan xyz", date=now[0]))
    assert "Use /scan" in api.sent[-1]["text"]


def test_rate_limits_and_one_slowdown_notice(setup):
    bot, api, now, _ = setup
    for i in range(tg.LIMITS["scans_per_hour"]):
        bot.handle(message(MINT, date=now[0]))
        now[0] += 3
    assert len(api.sent) == tg.LIMITS["scans_per_hour"]
    bot.handle(message(MINT, date=now[0]))
    assert "Slow down, try in" in api.sent[-1]["text"]
    bot.handle(message(MINT, date=now[0]))
    assert len(api.sent) == tg.LIMITS["scans_per_hour"] + 1
    # The chat reply cap is separate from the scan cap and scoped to each chat.
    for i in range(tg.LIMITS["chats_per_hour"]):
        allowed, _, _ = bot.limits.allow(2, "chat", 1_800_010_000 + i * 3)
        assert allowed
    assert not bot.limits.allow(2, "chat", 1_800_010_100)[0]
    assert bot.limits.allow(3, "chat", 1_800_010_100)[0]


def test_minimum_reply_gap(setup):
    bot, api, now, _ = setup
    bot.handle(message("/help", date=now[0]))
    now[0] += 0.5
    bot.handle(message("/help", date=now[0]))
    assert len(api.sent) == 2 and "Slow down" in api.sent[-1]["text"]
    bot.handle(message("/help", date=now[0]))
    assert len(api.sent) == 2


def test_private_token_file_and_env_override(tmp_path, monkeypatch):
    monkeypatch.delenv("SLAB_TELEGRAM_TOKEN", raising=False)
    path = tmp_path / "telegram.key"
    path.write_text("fake-token\n")
    path.chmod(0o644)
    with pytest.raises(tg.TelegramError, match="chmod 600"):
        tg.load_token(path)
    path.chmod(0o600)
    assert tg.load_token(path) == "fake-token"
    monkeypatch.setenv("SLAB_TELEGRAM_TOKEN", "env-token")
    assert tg.load_token(path) == "env-token"


def test_token_never_in_error_or_logs(caplog):
    token = "12345:SECRET_NEVER_LOG"
    def fail(request, timeout):
        raise urllib.error.URLError(request.full_url)
    api = tg.TelegramAPI(token, opener=fail)
    with caplog.at_level(logging.WARNING):
        with pytest.raises(tg.TelegramError) as err:
            api.call("getMe")
    assert token not in str(err.value)
    assert token not in caplog.text


def test_model_prompt_stop_and_single_cpu_load(setup, monkeypatch):
    bot, _, _, _ = setup
    from packages.model import checkpoint
    from packages.inference import generate
    paths = []
    monkeypatch.setattr(checkpoint, "latest", lambda p: Path("/tmp/fake-checkpoint"))
    class FakeGenerator:
        def __init__(self, path, device):
            paths.append((path, device))
        def sample(self, prompt, max_new_tokens, stop, temperature=0.8):
            assert prompt == "User: Tell me a story\nSLAB:"
            assert stop == "\nUser:"
            return SimpleNamespace(text="Hello\nUser: ignored")
    monkeypatch.setattr(generate, "SlabGenerator", FakeGenerator)
    assert bot._model("Tell me a story") == "🧠 SLAB (learning) Hello"
    assert bot._model("Tell me a story") == "🧠 SLAB (learning) Hello"
    assert paths == [(Path("/tmp/fake-checkpoint"), "auto-cpu")]


def test_polling_network_error_backs_off_and_keeps_running(setup, caplog):
    bot, _, _, _ = setup
    attempts, sleeps = [], []
    class FlakyAPI:
        def call(self, method, **payload):
            attempts.append(method)
            if method == "getUpdates" and attempts.count("getUpdates") == 1:
                raise tg.TelegramError("network down")
            raise KeyboardInterrupt
    bot.api = FlakyAPI()
    with caplog.at_level(logging.WARNING):
        bot.sleep = sleeps.append
        bot.run()
    assert attempts == ["getUpdates", "getUpdates"]
    assert sleeps == [1]
    assert "retrying" in caplog.text


def test_send_error_uses_poll_backoff(setup, monkeypatch):
    bot, _, now, _ = setup
    sleeps = []
    class SendFailAPI:
        def __init__(self):
            self.polls = 0
        def call(self, method, **payload):
            if method == "getUpdates":
                self.polls += 1
                if self.polls == 1:
                    return [message("/help", date=now[0])]
                raise KeyboardInterrupt
            if method == "sendMessage":
                raise tg.TelegramError("send failed")
            raise AssertionError(method)
    api = SendFailAPI()
    bot.api = api
    bot.sleep = sleeps.append
    bot.run()
    assert api.polls == 2 and sleeps == [1]


def test_bubble_photo_and_investigation_commands(setup, monkeypatch):
    bot, api, now, _ = setup
    from packages.chain import intelligence, forensics, metrics
    graph = Answer("", "bubble_map", "incomplete", "2 holder bubbles; 1 observed funding group.",
                   coverage="2 visible holders; partial history",
                   data={"nodes": [{"id": MINT, "kind": "mint", "label": "mint"},
                                   {"id": "holder", "kind": "holder", "label": "holder"}],
                         "edges": [{"source": MINT, "target": "holder", "kind": "holds"}],
                         "holders": [{"owner": "holder", "pct": 25.0}]})
    monkeypatch.setattr(intelligence, "bubble_map", lambda _: graph)
    monkeypatch.setattr(intelligence, "wallet_relationships", lambda _: Answer("", "wallet_relationships", "incomplete",
        "One observed counterparty.", coverage="1 of 8 recent transactions", data={}))
    monkeypatch.setattr(forensics, "account_kind", lambda _: {"kind": "mint"})
    monkeypatch.setattr(tg, "render_png", lambda _: b"\x89PNG\r\n\x1a\nimage")
    monkeypatch.setattr(tg.chain_ask, "ask", lambda q, session=None: Answer(q, "holders", "ok",
        "Top 1 token account holds 25.00% of supply.", data={"holder_rows": [
            {"rank": 1, "address": MINT, "pct": 25.0, "balance": "250000000", "label": None, "transactions": []}]}))
    for command in (f"/bubble {MINT}", f"/holders {MINT}", f"/wallet {MINT}", f"/trace {MINT}"):
        bot.handle(message(command, date=now[0]))
        now[0] += 3
    assert api.photos and api.photos[0]["photo"].startswith(b"\x89PNG")
    assert "partial history" in api.photos[0]["caption"]
    assert "25.00%" in api.sent[0]["text"]
    assert "One observed counterparty" in api.sent[1]["text"]
    assert "holder bubbles" in api.sent[2]["text"]


def test_status_commands_and_owner_credit_warning(setup, monkeypatch):
    bot, api, now, _ = setup
    from packages.chain import helius_credits, metrics
    monkeypatch.setattr(metrics, "dex_volume", lambda: Answer("", "dex_volume", "ok", "Volume is $100."))
    monkeypatch.setattr(metrics, "network_activity", lambda: Answer("", "network_activity", "ok", "100 TPS."))
    monkeypatch.setattr(helius_credits, "status", lambda: {"remaining_daily": 9_000, "allocated_daily": 10_000,
        "remaining_monthly": 290_000, "allocated_monthly": 300_000,
        "account": {"verified": False}, "warnings": ["SLAB Helius daily allocation reached 50%."]})
    monkeypatch.setenv("SLAB_TREASURY", "")
    for command in ("/volume", "/activity", "/credits", "/brain", "/evolution", "/treasury"):
        bot.handle(message(command, date=now[0]))
        now[0] += 3
    text = [x["text"] for x in api.sent]
    assert "Volume is $100." in text
    assert "100 TPS." in text
    assert any("9,000/10,000" in x and "unverified" in x for x in text)
    assert any("SLAB brain" in x or "no accepted local checkpoint" in x for x in text)
    assert any("SLAB evolution" in x for x in text)
    assert any("not configured" in x for x in text)
    monkeypatch.setenv("SLAB_TELEGRAM_OWNER_CHAT_ID", "42")
    monkeypatch.setattr(helius_credits, "pending_warnings", lambda: [("2026-12", "monthly", 50, "50% used")])
    marked = []
    monkeypatch.setattr(helius_credits, "mark_warning_sent", lambda *args: marked.append(args))
    bot._owner_warnings()
    assert api.sent[-1]["chat_id"] == 42 and "50% used" in api.sent[-1]["text"]
    assert marked == [("2026-12", "monthly", 50)]


def test_send_photo_multipart_without_real_telegram():
    captured = []
    def opener(request, timeout):
        captured.append(request)
        return io.BytesIO(json.dumps({"ok": True, "result": {"message_id": 1}}).encode())
    api = tg.TelegramAPI("FAKE_TOKEN", opener=opener)
    result = api.send_photo(7, b"\x89PNG\r\n\x1a\nimage", "Bubble map", 8)
    assert result["message_id"] == 1
    assert b"image/png" in captured[0].data and b"\x89PNG\r\n\x1a\nimage" in captured[0].data
    assert b"Bubble map" in captured[0].data
