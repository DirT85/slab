import time

import pytest

from packages.chain import live_launches
from packages.chain.budget import ProviderBudget, QuotaExceeded
from packages.chain.providers.base import Declaration, UpstreamError
from packages.chain.router import Router

MINT = "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"
PAYER = "D8RW4qhU9pXrjFZk1DVJyzBbcYxMvHqXePDuTB3L9vkX"


class FakePublic:
    def __init__(self, fail=False):
        self.declaration = Declaration("solana_rpc", "rpc", ["getSignaturesForAddress", "getTransaction"],
                                       "test", "free", "", "", "", "", "none")
        self.budget = ProviderBudget("solana_rpc", rate_per_s=100, burst=100, daily_calls=8000)
        self.calls = []
        self.fail = fail

    def supports(self, method):
        return method in self.declaration.methods

    def status(self):
        return {}

    def call(self, method, params=None):
        self.budget.spend(method)
        self.calls.append(method)
        if self.fail:
            raise UpstreamError("HTTP 429")
        if method == "getSignaturesForAddress":
            return [{"signature": "CREATE", "slot": 3, "blockTime": int(time.time()) - 700, "err": None}]
        return {"slot": 3, "blockTime": int(time.time()) - 700,
                "transaction": {"message": {"accountKeys": [{"pubkey": PAYER}], "instructions": [
                    {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
                     "parsed": {"type": "initializeMint2", "info": {"mint": MINT}}}]}},
                "meta": {"fee": 5000, "err": None, "innerInstructions": [],
                         "preTokenBalances": [], "postTokenBalances": []}}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "feed.db"))
    monkeypatch.setattr(live_launches, "opted_in", lambda: False)
    monkeypatch.setattr("packages.chain.token_meta.opted_in", lambda: False)
    monkeypatch.setattr("packages.chain.token_meta.token_meta_batch", lambda mints, **kwargs: {mint: {"name": None, "symbol": None, "image": None, "decimals": None, "source": None} for mint in mints})
    fake = FakePublic()
    monkeypatch.setattr(live_launches, "feed_router", lambda: Router(rpc_providers=[fake]))
    return fake


def test_viewer_only_poll_discovers_and_dedupes_without_helius(setup, monkeypatch):
    from packages.chain.providers.helius_optional import HeliusOptional
    monkeypatch.setattr(HeliusOptional, "call", lambda *args: (_ for _ in ()).throw(AssertionError("Helius called")))
    fake = setup
    assert fake.calls == []  # no viewer, no chain calls
    now = time.time()
    first = live_launches.view(now=now)
    assert first["launches"][0]["mint"] == MINT
    assert first["launches"][0]["creator"] == PAYER
    assert first["launches"][0]["signals"] == []
    assert len(fake.calls) == 2
    assert live_launches.view(now=now + 10)["launches"] == first["launches"]
    assert len(fake.calls) == 2  # shared 30-second cache
    live_launches.view(now=now + 31)
    assert len(live_launches.view(now=now + 32)["launches"]) == 1


def test_filtered_create_scan_finds_mint_without_sampling_buys(setup, monkeypatch):
    monkeypatch.setattr(live_launches, "opted_in", lambda: True)
    monkeypatch.setattr(live_launches, "_key", lambda: "fixture-key")
    class Helius:
        def http(self, method, url, **kwargs):
            assert method == "parsedEventsScan"
            assert kwargs["json"]["match"]["programs"][0]["instructions"] == ["create", "create_v2"]
            assert kwargs["json"]["budget"]["maxScannedTransactions"] == 2000
            return type("Response", (), {"json": lambda self: {"data": [{"signature": "CREATE", "err": None}]}})()
    monkeypatch.setattr(live_launches, "HeliusOptional", Helius)
    result = live_launches.view(now=time.time())
    assert result["launches"][0]["mint"] == MINT
    assert setup.calls == ["getTransaction"]


def test_feed_router_contains_only_public_rpc(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "public-only.db"))
    monkeypatch.setenv("SLAB_SOLANA_RPC", "https://mainnet.helius-rpc.com/?api-key=must-not-use")
    monkeypatch.setattr(live_launches, "_router", None)
    router = live_launches.feed_router()
    assert len(router.rpc) == 1
    assert isinstance(router.rpc[0], live_launches.SolanaRPC)
    assert isinstance(router.rpc[0].budget, live_launches.FeedBudget)
    assert router.rpc[0].url == live_launches.DEFAULT_URL
    assert all(p.declaration.name != "helius_optional" for p in router.rpc)


def test_five_percent_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "quota.db"))
    original = ProviderBudget("solana_rpc", rate_per_s=100, burst=100, daily_calls=100)
    budget = live_launches.FeedBudget(original)
    assert budget.slice.daily_calls == 5
    for _ in range(4):
        live_launches._db().execute("UPDATE live_feed_state SET last_request=0")
        budget.spend("getTransaction")
    assert budget.slice.used()[0] == 4
    with pytest.raises(QuotaExceeded):
        budget.spend("getTransaction")
    assert original.used()[0] == 4


def test_http_429_backs_off_five_minutes(setup):
    setup.fail = True
    now = time.time()
    first = live_launches.view(now=now)
    assert first["status"] == "paused" and "429" in first["reason"]
    assert first["paused_until"] == now + 300
    calls = len(setup.calls)
    live_launches.view(now=now + 299)
    assert len(setup.calls) == calls
    live_launches.view(now=now + 301)
    assert len(setup.calls) > calls
