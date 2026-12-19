"""Offline shared-intelligence, credit-ledger and image tests."""
from __future__ import annotations

import json
import time
import zlib
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from apps.api import chain_routes, server
from packages.chain import ask, cache, forensics, helius_credits, intelligence, store
from packages.chain.bubble_image import render_png
from packages.chain.budget import ClientLimiter, QuotaExceeded
from packages.chain.result import Answer, Evidence, account_link, tx_link
from packages.chain.router import set_router

MINT = "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"
OWNER_A = "CXozChZgj5SB6vPnEYpjUaY8UW3ME86W7He4Bxy3j3dz"
OWNER_B = "8Xcz87qtNLvt8KrAmh7dh1iZRJTuXoU8gwhVfUqJcRv"
FUNDER = "9Xcz87qtNLvt8KrAmh7dh1iZRJTuXoU8gwhVfUqJcRv"
TOKEN_ACCOUNT = "AXozChZgj5SB6vPnEYpjUaY8UW3ME86W7He4Bxy3j3dz"


class FakeRouter:
    def __init__(self):
        self.calls = []
        self.market = SimpleNamespace(token_pairs=lambda _: [])

    def status(self):
        return []

    def rpc_call(self, method, params=None):
        self.calls.append(method)
        if method == "getTokenAccounts":
            return {"token_accounts": [
                {"address": TOKEN_ACCOUNT, "owner": OWNER_A, "amount": 300_000_000},
                {"address": "BXozChZgj5SB6vPnEYpjUaY8UW3ME86W7He4Bxy3j3dz", "owner": OWNER_B, "amount": 250_000_000}],
                "total": 2}, "helius_optional"
        if method == "getSignaturesForAddress":
            return [{"signature": "sig1", "blockTime": 1_800_000_000, "slot": 5, "err": None}], "solana_rpc"
        if method == "getTransaction":
            return {"slot": 5, "blockTime": 1_800_000_000,
                    "transaction": {"message": {"accountKeys": [{"pubkey": OWNER_A}, {"pubkey": FUNDER}],
                                                "instructions": [{"programId": "11111111111111111111111111111111",
                                                                  "parsed": {"type": "transfer", "info": {"source": OWNER_A,
                                                                                                       "destination": FUNDER, "lamports": 1_000_000_000}}}]}},
                    "meta": {"fee": 5000, "err": None, "innerInstructions": [],
                             "preTokenBalances": [], "postTokenBalances": []}}, "solana_rpc"
        raise AssertionError(method)


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "chain.db"))
    monkeypatch.setenv("SLAB_HELIUS_KEY_FILE", str(tmp_path / "none.key"))
    monkeypatch.delenv("SLAB_HELIUS_KEY", raising=False)
    monkeypatch.delenv("SLAB_HELIUS_PROJECT_ID", raising=False)
    cache.clear_memory()
    fake = FakeRouter()
    set_router(fake)
    monkeypatch.setattr(chain_routes, "_limiter", ClientLimiter(per_window=100, window_s=60))
    yield fake
    set_router(None)


def _trace(owner, sig):
    c = store.conn()
    c.execute("INSERT INTO wallet_sync(address,oldest_sig,reached_start,tx_count,updated_at) VALUES(?,?,1,1,?)",
              (owner, sig, time.time()))
    c.execute("INSERT INTO txs(signature,source,fetched_at,raw,err) VALUES(?,?,?, ?,0)",
              (sig, "solana_rpc", time.time(), b"indexed"))
    c.execute("INSERT INTO sol_transfers(signature,ix,source,destination,lamports,block_time) VALUES(?,?,?,?,?,?)",
              (sig, 0, FUNDER, owner, 1_000_000_000, 1_800_000_000))


def test_bubble_graph_helius_page_local_funding_and_cache(isolated, monkeypatch):
    _trace(OWNER_A, "fund-a")
    _trace(OWNER_B, "fund-b")
    monkeypatch.setattr(forensics, "account_kind", lambda _: {"kind": "mint", "program": "SPL Token", "parsed": {"decimals": 6}})
    monkeypatch.setattr(forensics, "token_report", lambda *_: Answer("", "token_report", "ok", "", data={
        "supply": "1000", "decimals": 6, "holders": [{"token_account": TOKEN_ACCOUNT,
                                                  "owner": OWNER_A, "amount": "300"}]}))
    monkeypatch.setattr(forensics, "token_origin", lambda *_a, **_kw: Answer("", "token_origin", "ok", "",
        facts=[f"Mint initialized; fee paid by {OWNER_A}."], data={"creator": OWNER_A},
        evidence=[Evidence("tx", "mint-tx", tx_link("mint-tx"))]))
    answer = intelligence.bubble_map(MINT)
    assert answer.intent == "bubble_map" and answer.status == "ok"
    assert answer.data["coverage"]["holder_census_complete"] is True
    assert answer.data["coverage"]["top10_pct"] == 55
    assert answer.data["coverage"]["sample_top10_pct"] == 55
    assert answer.data["clusters"][0]["wallets"] == [OWNER_A, OWNER_B]
    assert any(e["kind"] == "funded" and "fund-a" in e["evidence"]["link"] for e in answer.data["edges"])
    assert answer.data["creator"] == OWNER_A
    assert answer.data["creator_associations"][0]["kind"] == "current_holder"
    assert all(i["evidence"] for i in answer.data["indicators"])
    assert "common control is unverified" in answer.data["indicators"][1]["line"]
    assert intelligence.bubble_map(MINT).cached is True
    assert isolated.calls.count("getTokenAccounts") == 1
    png = render_png(answer.to_dict())
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and len(png) < 1_000_000


def test_wallet_history_indexes_verified_transactions_and_routes(isolated):
    answer = intelligence.wallet_relationships(OWNER_A)
    assert answer.intent == "wallet_relationships"
    assert answer.data["counterparties"] == 1
    assert any("sig1" in e.link for e in answer.evidence)
    assert store.conn().execute("SELECT source FROM txs WHERE signature='sig1'").fetchone()[0] == "solana_rpc"
    assert ask.classify(f"bubble map {MINT}") == ("bubble_map", MINT)
    assert ask.classify(f"investigate wallet {OWNER_A}") == ("wallet_relationships", OWNER_A)


def test_bubble_api_and_infrastructure_credits(isolated, monkeypatch):
    monkeypatch.setattr(intelligence, "bubble_map", lambda mint: Answer("", "bubble_map", "ok", "map", data={"mint": mint}))
    client = TestClient(server.APP)
    assert client.get(f"/chain/bubble/{MINT}").json()["intent"] == "bubble_map"
    credits = client.get("/chain/credits").json()
    assert credits["allocated_monthly"] == 300_000 and credits["allocated_daily"] == 10_000
    assert credits["breakdown"] == []
    assert client.get("/chain/credits/owner").status_code == 401
    assert client.get("/chain/credits/owner", headers={"authorization": "Bearer test-owner-token"}).status_code == 200
    infra = client.get("/chain/infrastructure").json()
    assert infra["helius"]["account"]["verified"] is False


def test_credit_costs_caps_breakdown_and_warnings(isolated, monkeypatch):
    monkeypatch.setenv("SLAB_HELIUS_DAILY_CREDITS", "100")
    monkeypatch.setenv("SLAB_HELIUS_MONTHLY_CREDITS", "100")
    monkeypatch.setenv("SLAB_HELIUS_RPS", "100")
    assert helius_credits.cost("getTokenAccounts") == 10
    assert helius_credits.cost("getTransaction") == 1
    assert helius_credits.cost("getTransactionsForAddress", [OWNER_A, {"limit": 250}]) == 30
    with helius_credits.investigation("bubble:test"):
        for _ in range(10):
            helius_credits.reserve("getTokenAccounts", 10)
    s = helius_credits.status(refresh=False, include_breakdown=True)
    assert s["remaining_daily"] == 0 and s["remaining_monthly"] == 0
    assert s["breakdown"][0]["investigation"] == "bubble:test"
    assert len(s["warnings"]) == 6  # daily + monthly at 50%, 75%, 90%
    with pytest.raises(QuotaExceeded):
        helius_credits.reserve("getTokenAccounts", 10)


def test_account_wide_usage_gate_and_hard_rps(isolated, monkeypatch):
    monkeypatch.setenv("SLAB_HELIUS_PROJECT_ID", "project123")
    monkeypatch.setenv("SLAB_HELIUS_ACCOUNT_BUFFER", "100")
    monkeypatch.setenv("SLAB_HELIUS_RPS", "1")
    monkeypatch.setattr(helius_credits, "refresh_account_usage", lambda force=False: {
        "verified": True, "credits_remaining": 105})
    store.conn().execute("INSERT OR REPLACE INTO helius_account_usage VALUES(1,?,?,?,?,?,?,?)",
                         (time.time(), 1, 1000, 895, 105, "2027-01-01", ""))
    with pytest.raises(QuotaExceeded, match="account credits"):
        helius_credits.reserve("getTokenAccounts", 10)
    monkeypatch.setenv("SLAB_HELIUS_ACCOUNT_BUFFER", "0")
    helius_credits.reserve("getTransaction", 1)
    with pytest.raises(QuotaExceeded, match="rate limit"):
        helius_credits.reserve("getTransaction", 1)


def test_admin_usage_parsing_without_real_network(isolated, monkeypatch):
    monkeypatch.setenv("SLAB_HELIUS_PROJECT_ID", "project123")
    from packages.chain.providers import helius_optional
    monkeypatch.setattr(helius_optional, "_key", lambda: "fake-key")
    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return {"creditsRemaining": 1234, "creditsUsed": 8766,
                    "subscriptionDetails": {"creditsLimit": 10_000, "billingCycle": {"end": "2027-01-01"}}}
    monkeypatch.setattr(helius_credits.requests, "get", lambda *a, **kw: Response())
    assert helius_credits.refresh_account_usage(force=True)["credits_remaining"] == 1234
    assert helius_credits.status(refresh=False)["account"]["verified"] is True


def test_legacy_credits_are_imported_once(isolated):
    day = time.strftime("%Y-%m-%d", time.gmtime())
    store.conn().execute("INSERT INTO usage(provider,day,method,calls,credits) VALUES(?,?,?,?,?)",
                         ("helius_optional", day, "getTokenLargestAccounts", 5, 5))
    assert helius_credits.status(refresh=False)["used_daily"] == 5
    assert helius_credits.status(refresh=False)["used_daily"] == 5
    assert helius_credits.status(refresh=False, include_breakdown=True)["breakdown"][0]["investigation"] == "legacy"


def test_helius_holder_method_charges_ten_and_hides_key(isolated, monkeypatch):
    from packages.chain.providers.helius_optional import HeliusOptional
    keyfile = store.db_path().parent / "helius.key"
    keyfile.write_text("SECRET_TOKEN")
    keyfile.chmod(0o600)
    monkeypatch.setenv("SLAB_HELIUS_KEY_FILE", str(keyfile))
    provider = HeliusOptional()
    class Response:
        ok = True
        status_code = 200
        def json(self):
            return {"result": {"token_accounts": []}}
    requests = []
    def request(*a, **kw):
        requests.append(a[1])
        return Response()
    monkeypatch.setattr(provider.session, "request", request)
    assert provider.call("getTokenAccounts", {"mint": MINT, "page": 1, "limit": 10}) == {"token_accounts": []}
    assert helius_credits.status(refresh=False)["used_daily"] == 10
    assert "SECRET_TOKEN" not in str(provider.status())
    assert len(requests) == 1


def test_helius_transaction_is_locally_indexed(isolated):
    from packages.chain.router import Router
    class HeliusTx:
        declaration = SimpleNamespace(name="helius_optional")
        def __init__(self):
            self.calls = 0
        def supports(self, method):
            return method == "getTransaction"
        def call(self, method, params):
            self.calls += 1
            return {"slot": 5, "blockTime": 1_800_000_000,
                    "transaction": {"message": {"accountKeys": [OWNER_A], "instructions": []}},
                    "meta": {"fee": 5000, "err": None, "innerInstructions": [],
                             "preTokenBalances": [], "postTokenBalances": []}}
    provider = HeliusTx()
    r = Router(rpc_providers=[provider])
    params = ["helius-tx", {"encoding": "jsonParsed"}]
    assert r.rpc_call("getTransaction", params)[1] == "helius_optional"
    assert r.rpc_call("getTransaction", params)[1] == "local_index"
    assert provider.calls == 1
    assert store.conn().execute("SELECT source FROM txs WHERE signature='helius-tx'").fetchone()[0] == "helius_optional"


def test_router_prefers_cached_native_and_falls_back_after_credit_cutoff(isolated):
    from packages.chain.router import Router
    class Native:
        declaration = SimpleNamespace(name="solana_rpc")
        def __init__(self): self.calls = []
        def supports(self, method): return method in {"getBalance", "getTokenLargestAccounts"}
        def call(self, method, params):
            self.calls.append(method)
            return {"value": 123}
    class LimitedHelius:
        declaration = SimpleNamespace(name="helius_optional")
        def supports(self, method): return method == "getTokenLargestAccounts"
        def call(self, method, params): raise QuotaExceeded("credits exhausted")
    native = Native()
    router = Router(rpc_providers=[native, LimitedHelius()])
    assert router.rpc_call("getBalance", [OWNER_A])[1] == "solana_rpc"
    assert router.rpc_call("getBalance", [OWNER_A])[1] == "solana_rpc"
    assert native.calls.count("getBalance") == 1
    assert router.rpc_call("getTokenLargestAccounts", [MINT])[1] == "solana_rpc"
