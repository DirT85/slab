"""Chain Intelligence acceptance tests (amendment §17: 1, 2, 6, 7, 8, 9, 10). Offline: fake upstreams."""
from __future__ import annotations

import os
import threading
import time

import pytest

from packages.chain import ask as ask_mod
from packages.chain import cache, forensics, store
from packages.chain.budget import ClientLimiter, ProviderBudget, QuotaExceeded
from packages.chain.providers.base import Declaration, UpstreamError
from packages.chain.providers.helius_optional import HeliusOptional, opted_in
from packages.chain.router import Router, set_router

WALLET = "CXozChZgj5SB6vPnEYpjUaY8UW3ME86W7He4Bxy3j3dz"
FUNDER = "8Xcz87qtNLvt8KrAmh7dh1iZRJTuXoU8gwhVvFuqJcRv"
MINT = "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"
SYS = "11111111111111111111111111111111"
TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"


class FakeRPC:
    """Stands in for SolanaRPC: same declaration/budget/call surface, canned chain data, counts calls."""

    def __init__(self, name="fake_rpc", daily=10_000, fail=()):
        self.declaration = Declaration(name, "rpc", ["getSignaturesForAddress", "getTransaction", "getAccountInfo",
                                                    "getTokenSupply", "getTokenLargestAccounts", "getMultipleAccounts",
                                                    "getRecentPerformanceSamples", "getEpochInfo"],
                                       "test", "free", "", "", "", "", "none")
        self.budget = ProviderBudget(name, rate_per_s=1000, burst=1000, daily_calls=daily)
        self.calls: list[str] = []
        self.fail = set(fail)
        self.lock = threading.Lock()

    def supports(self, m):
        return m in self.declaration.methods

    def status(self):
        return {"declaration": {"name": self.declaration.name}, "usage_today": self.budget.remaining()}

    def call(self, method, params=None):
        self.budget.spend(method)
        with self.lock:
            self.calls.append(method)
        if method in self.fail:
            raise UpstreamError(f"{method}: HTTP 429")
        if method == "getSignaturesForAddress":
            return [{"signature": "SIGNEW", "blockTime": 1_765_000_100, "slot": 2, "err": None},
                    {"signature": "SIGOLD", "blockTime": 1_765_000_000, "slot": 1, "err": None}]
        if method == "getTransaction":
            return {"slot": 1, "blockTime": 1_765_000_000, "transaction": {"message": {
                "accountKeys": [{"pubkey": FUNDER}, {"pubkey": WALLET}, {"pubkey": SYS}],
                "instructions": [{"programId": SYS, "parsed": {"type": "transfer", "info": {
                    "source": FUNDER, "destination": WALLET, "lamports": 34_990_000}}}]}},
                "meta": {"fee": 5000, "err": None, "innerInstructions": [], "preTokenBalances": [], "postTokenBalances": []}}
        if method == "getAccountInfo":
            return {"value": {"owner": TOKEN, "lamports": 1, "executable": False, "data": {"parsed": {
                "type": "mint", "info": {"decimals": 6, "mintAuthority": None, "freezeAuthority": FUNDER}}}}}
        if method == "getTokenSupply":
            return {"value": {"uiAmountString": "1000"}}
        if method == "getTokenLargestAccounts":
            return {"value": [{"address": "TA1" + "1" * 40, "uiAmountString": "600"},
                              {"address": "TA2" + "1" * 40, "uiAmountString": "100"}]}
        if method == "getMultipleAccounts":
            return {"value": [{"data": {"parsed": {"info": {"owner": "OWNERA"}}}}, {"data": {"parsed": {"info": {"owner": "OWNERB"}}}}]}
        raise AssertionError(method)


class FakeLlama:
    def __init__(self, fail=False):
        self.fail, self.calls = fail, 0
        self.declaration = Declaration("fake_llama", "analytics", ["dex_volume_chain"], "", "free", "", "", "", "", "none")

    def status(self):
        return {"declaration": {"name": "fake_llama"}}

    def dex_volume(self, chain="solana"):
        self.calls += 1
        if self.fail:
            raise UpstreamError("down")
        day = int(time.time()) // 86400 * 86400
        return {"totalDataChart": [[day - 2 * 86400, 1.0e9], [day - 86400, 9.72e8], [day, 1.0e8]], "protocols": [{}, {}]}


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "chain.db"))
    rpc, llama = FakeRPC(), FakeLlama()
    cache.clear_memory()
    set_router(Router(rpc_providers=[rpc], analytics=llama))
    yield rpc, llama
    set_router(None)


# 1 + 2: no Helius key, no paid API — core answers still work
def test_runs_without_helius_or_paid_apis(fake, monkeypatch):
    monkeypatch.delenv("SLAB_HELIUS_KEY", raising=False)
    monkeypatch.delenv("SLAB_HELIUS_OPT_IN", raising=False)
    assert not opted_in()
    a = ask_mod.ask(f"where did {WALLET} get its first SOL?")
    assert a.status == "ok" and a.data["funder"] == FUNDER


def test_helius_disabled_by_default_even_with_key(monkeypatch):
    monkeypatch.setenv("SLAB_HELIUS_KEY", "SECRETKEY123")
    monkeypatch.delenv("SLAB_HELIUS_OPT_IN", raising=False)
    h = HeliusOptional()
    assert not h.declaration.enabled and not h.supports("getTransaction")
    with pytest.raises(PermissionError):
        h.http("getSlot", "https://example.invalid")
    assert "SECRETKEY123" not in str(h.status())  # key never exposed


# 6: identical questions reuse cached data
def test_repeated_questions_hit_cache(fake):
    rpc, llama = fake
    first = ask_mod.ask("What was Solana's DEX volume yesterday?")
    for _ in range(50):
        again = ask_mod.ask("what was solana dex volume yesterday")
    assert llama.calls == 1 and again.cached and again.summary == first.summary
    assert cache.hit_rate()["hits"] >= 50


def test_concurrent_identical_requests_coalesce(fake):
    rpc, _ = fake
    out = []
    ts = [threading.Thread(target=lambda: out.append(forensics.wallet_history(WALLET))) for _ in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(out) == 20 and rpc.calls.count("getSignaturesForAddress") == 1


# 7: quotas can't be exceeded by public users
def test_provider_quota_cuts_off_before_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "q.db"))
    b = ProviderBudget("p", rate_per_s=1000, burst=1000, daily_calls=10, stop_at=0.9)
    for _ in range(9):
        b.spend("m")
    with pytest.raises(QuotaExceeded):
        b.spend("m")
    assert b.used()[0] == 9


def test_client_limit(fake):
    lim = ClientLimiter(per_window=3, window_s=60)
    for _ in range(3):
        lim.check("alice")
    with pytest.raises(QuotaExceeded):
        lim.check("alice")
    lim.check("bob")  # others unaffected


def test_api_rate_limits_public_clients(fake):
    from fastapi.testclient import TestClient

    import apps.api.chain_routes as cr
    import apps.api.server as srv
    cr._limiter = ClientLimiter(per_window=2, window_s=60)
    c = TestClient(srv.APP)
    codes = [c.get("/chain/ask", params={"q": "dex volume yesterday"}).status_code for _ in range(4)]
    assert codes == [200, 200, 429, 429]
    assert c.get("/chain/wallet/not-an-address").status_code in (400, 429)


# 8: missing data -> honest incomplete/unavailable, never invented numbers
def test_unavailable_upstream_is_reported_not_invented(fake):
    rpc, _ = fake
    rpc.fail = {"getTokenLargestAccounts"}
    a = forensics.token_report(MINT)
    assert a.status == "incomplete" and a.data["holders"] == []
    assert any("unavailable" in l for l in a.limitations)
    assert "Freeze authority: " + FUNDER + "." in a.facts  # what we *could* fetch is still reported


def test_zero_supply_mint_has_no_holder_percentages(fake, monkeypatch):
    rpc, _ = fake
    original = rpc.call

    def call(method, params=None):
        if method == "getTokenSupply":
            return {"value": {"uiAmountString": "0"}}
        return original(method, params)

    monkeypatch.setattr(rpc, "call", call)
    a = forensics.token_report(MINT)
    assert a.data["supply"] == "0" and a.data["holders"] == []
    assert "getTokenLargestAccounts" not in rpc.calls


def test_active_wallets_is_not_faked(fake):
    a = ask_mod.ask("How many wallets were active on Solana today?")
    assert a.status == "unavailable" and not any(ch.isdigit() for ch in a.summary)


def test_dex_volume_uses_only_completed_days_and_labels_source(fake):
    a = ask_mod.ask("solana dex volume yesterday")
    assert a.data["volume_usd"] == 9.72e8  # not today's partial day
    assert a.verification == "third-party aggregate" and a.source and a.metric_definition and a.observed_at


def test_stale_cache_served_when_upstream_down(fake):
    rpc, llama = fake
    ask_mod.ask("solana dex volume yesterday")
    store.conn().execute("UPDATE cache SET expires_at=0")
    cache.clear_memory()
    llama.fail = True
    a = ask_mod.ask("solana dex volume yesterday")
    assert a.status == "ok" and a.stale


# 9: evidence is independently verifiable
def test_every_fact_has_verifiable_evidence(fake):
    a = forensics.funding_source(WALLET)
    assert a.verification == "on-chain evidence"
    links = [e.link for e in a.evidence]
    assert any("SIGOLD" in l for l in links) and any(FUNDER in l for l in links)
    assert a.hypotheses and "common ownership" in a.hypotheses[0]  # facts vs hypotheses kept apart


def test_index_dedups_and_serves_locally(fake):
    rpc, _ = fake
    from packages.chain.index import get_tx, summary
    get_tx("SIGOLD")
    get_tx("SIGOLD")
    assert rpc.calls.count("getTransaction") == 1 and summary()["indexed_transactions"] == 1


# 10: no financial transaction is possible
def test_rpc_is_read_only_allowlist():
    from packages.chain.providers.solana_rpc import METHODS, SolanaRPC
    assert not any(m.startswith(("send", "request", "simulate")) for m in METHODS)
    with pytest.raises(ValueError):
        SolanaRPC().call("sendTransaction", ["x"])


def test_unknown_question_lists_capabilities(fake):
    a = ask_mod.ask("what's the weather")
    assert a.status == "unavailable" and a.facts == ask_mod.CAN_ANSWER


def test_infrastructure_endpoint(fake):
    from fastapi.testclient import TestClient

    import apps.api.server as srv
    d = TestClient(srv.APP).get("/chain/infrastructure").json()
    assert d["external_costs_usd"]["today"] == 0.0 and "hit_rate" in d["cache"]


def test_token_origin_finds_creator_and_other_launches(fake):
    rpc, _ = fake
    other = "OTHERMINT" + "1" * 33

    real_call = rpc.call

    def call(method, params=None):
        if method == "getTransaction":
            sig = params[0]
            mint = MINT if sig == "SIGOLD" else other
            return {"slot": 1, "blockTime": 1_765_000_000, "transaction": {"message": {
                "accountKeys": [{"pubkey": FUNDER}, {"pubkey": mint}],
                "instructions": [{"programId": TOKEN, "parsed": {"type": "initializeMint2", "info": {"mint": mint}}}]}},
                "meta": {"fee": 5000, "err": None, "innerInstructions": [], "preTokenBalances": [], "postTokenBalances": []}}
        return real_call(method, params)

    rpc.call = call
    a = ask_mod.ask(f"who created {MINT} and what other tokens did they launch?")
    assert a.intent == "token_origin" and a.status == "ok"
    assert a.data["creator"] == FUNDER and [o["mint"] for o in a.data["other_mints"]] == [other]
    assert "not by itself evidence of wrongdoing" in a.hypotheses[0]


class FakeMarket:
    def __init__(self):
        self.calls = 0
        self.declaration = Declaration("fake_market", "analytics", ["token_pairs"], "", "free", "", "", "", "", "none")

    def status(self):
        return {"declaration": {"name": "fake_market"}}

    def token_pairs(self, mint):
        self.calls += 1
        now = time.time() * 1000
        return [{"dexId": "small", "pairAddress": "P2" + "1" * 40, "priceUsd": "0.5", "liquidity": {"usd": 900},
                 "volume": {"h24": 10}, "pairCreatedAt": now - 3.6e6},
                {"dexId": "raydium", "pairAddress": "P1" + "1" * 40, "priceUsd": "0.51", "liquidity": {"usd": 5000},
                 "volume": {"h24": 20000, "m5": 1, "h1": 2}, "txns": {"h24": {"buys": 3, "sells": 4}},
                 "pairCreatedAt": now - 2 * 3.6e6, "marketCap": 1000, "url": "https://dexscreener.com/solana/x"}]


def test_market_picks_most_liquid_pair_and_labels_third_party(fake):
    rpc, llama = fake
    m = FakeMarket()
    set_router(Router(rpc_providers=[rpc], analytics=llama, market=m))
    a = ask_mod.ask(f"price of {MINT}")
    assert a.intent == "market" and a.status == "ok" and "$0.51" in a.summary
    assert a.verification == "third-party aggregate"
    assert any("Very new pair" in h for h in a.hypotheses) and any("Low liquidity" in h for h in a.hypotheses)
    ask_mod.ask(f"liquidity of {MINT}")
    assert m.calls == 1  # second question served from cache


def test_helius_key_file_opt_in_and_fallback_order(tmp_path, monkeypatch):
    from packages.chain import router as router_mod
    from packages.chain.providers import helius_optional as h
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "h.db"))
    kf = tmp_path / "helius.key"
    monkeypatch.setenv("SLAB_HELIUS_KEY_FILE", str(kf))
    assert not h.opted_in()  # no file -> off
    kf.write_text("SECRETKEY456\n")
    kf.chmod(0o644)
    assert not h.opted_in()  # readable by others -> refused
    kf.chmod(0o600)
    assert h.opted_in()
    r = router_mod.Router()
    names = [p.declaration.name for p in r.rpc]
    assert names == ["solana_rpc", "helius_optional"]  # public first, Helius only as fallback
    assert "SECRETKEY456" not in str(r.status())
    assert r.rpc[1].budget.daily_credits == 10_000


def test_public_disabled_method_goes_to_optin_provider_first(fake):
    rpc, llama = fake
    paid = FakeRPC(name="helius_optional")
    set_router(Router(rpc_providers=[rpc, paid], analytics=llama))
    forensics.token_report(MINT)
    assert "getTokenLargestAccounts" in paid.calls and "getTokenLargestAccounts" not in rpc.calls
    assert "getTokenSupply" in rpc.calls and "getTokenSupply" not in paid.calls  # free first for the rest


def test_helius_key_file_accepts_pasted_url(tmp_path, monkeypatch):
    from packages.chain.providers import helius_optional as h
    kf = tmp_path / "k"
    kf.write_text("https://mainnet.helius-rpc.com/?api-key=abcd1234-ef56-7890-abcd-ef1234567890\n")
    kf.chmod(0o600)
    monkeypatch.setenv("SLAB_HELIUS_KEY_FILE", str(kf))
    assert h._key() == "abcd1234-ef56-7890-abcd-ef1234567890"
