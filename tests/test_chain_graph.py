"""Holder graph evidence, bounded progress, and provider-budget behavior."""
import threading

import pytest

from packages.chain import ask, graph
from packages.chain.budget import ClientLimiter, ProviderBudget
from packages.chain.providers.base import Declaration, UpstreamError
from packages.chain.router import Router, set_router

MINT = "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"
OWNERS = ["CXozChZgj5SB6vPnEYpjUaY8UW3ME86W7He4Bxy3j3dz",
          "8Xcz87qtNLvt8KrAmh7dh1iZRJTuXoU8gwhVvFuqJcRv",
          "Cws5UKR42wbok7PJ4pwYhSX7kGwVbkgdbP2sjhJKcE7f"]
FUNDERS = ["E6wyjYv8BL8CwfcbxNPuSmA9kgqfEfP8NvbdUSUeCsDF",
           "8Wrmkb3cDfNJbMx87uNCepmxRZahxhKmGLD1WdNSxWQT"]
PARENT = "D8RW4qhU9pXrjFZk1DVJyzBbcYxMvHqXePDuTB3L9vkX"
TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
SYS = "11111111111111111111111111111111"


class FakeRPC:
    def __init__(self, daily=100, fail_holders=False):
        self.declaration = Declaration("graph_fake", "rpc", ["getAccountInfo", "getTokenSupply",
            "getTokenLargestAccounts", "getMultipleAccounts", "getSignaturesForAddress", "getTransaction"],
            "test", "free", "", "", "", "", "none")
        self.budget = ProviderBudget("graph_fake", rate_per_s=1000, burst=1000, daily_calls=daily)
        self.calls = []
        self.fail_holders = fail_holders
        self.lock = threading.Lock()
        self.funding = {OWNERS[0]: FUNDERS[0], OWNERS[1]: FUNDERS[0], OWNERS[2]: FUNDERS[1],
                        FUNDERS[0]: PARENT, FUNDERS[1]: PARENT}

    def supports(self, method):
        return method in self.declaration.methods

    def status(self):
        return {"declaration": {"name": "graph_fake"}, "usage_today": self.budget.remaining()}

    def call(self, method, params=None):
        self.budget.spend(method)
        with self.lock:
            self.calls.append(method)
        if method == "getAccountInfo":
            return {"value": {"owner": TOKEN, "lamports": 1, "executable": False, "data": {"parsed": {
                "type": "mint", "info": {"decimals": 6, "mintAuthority": None, "freezeAuthority": None}}}}}
        if method == "getTokenSupply":
            return {"value": {"uiAmountString": "1000"}}
        if method == "getTokenLargestAccounts":
            if self.fail_holders:
                raise UpstreamError("getTokenLargestAccounts: HTTP 429")
            return {"value": [{"address": str(i + 2) * 32, "uiAmountString": str(400 - 100 * i)} for i in range(3)]}
        if method == "getMultipleAccounts":
            return {"value": [{"data": {"parsed": {"info": {"owner": x}}}} for x in OWNERS]}
        if method == "getSignaturesForAddress":
            address = params[0]
            return [{"signature": "SIG" + address, "blockTime": 1_765_000_000, "slot": 1, "err": None}]
        if method == "getTransaction":
            destination = params[0][3:]
            source = self.funding[destination]
            return {"slot": 1, "blockTime": 1_765_000_000, "transaction": {"message": {
                "accountKeys": [{"pubkey": source}, {"pubkey": destination}, {"pubkey": SYS}],
                "instructions": [{"programId": SYS, "parsed": {"type": "transfer", "info": {
                    "source": source, "destination": destination, "lamports": 25_000_000}}}]}},
                "meta": {"fee": 5000, "err": None, "innerInstructions": [],
                         "preTokenBalances": [], "postTokenBalances": []}}
        raise AssertionError(method)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "graph.db"))
    provider = FakeRPC()
    set_router(Router(rpc_providers=[provider]))
    yield provider
    set_router(None)


def test_bounded_resume_and_two_hop_clusters(fake):
    first = graph.holder_graph(MINT, 3)
    assert first.status == "incomplete"
    assert first.data["coverage"]["traced"] == 2
    assert first.data["coverage"]["untraced"] == 1
    assert len([e for e in first.data["edges"] if e["kind"] == "funded" and not e.get("hop")]) == 2
    used_after_first = len(fake.calls)
    second = graph.holder_graph(MINT, 3)
    assert second.status == "ok"
    assert second.data["coverage"]["traced"] == 3
    assert len(second.data["clusters"]) == 1
    assert sorted(second.data["clusters"][0]["holders"]) == sorted(OWNERS)
    assert len([e for e in second.data["edges"] if e.get("hop") == 2]) == 2
    assert all(e["evidence"]["link"].startswith("https://solscan.io/") for e in second.data["edges"])
    assert "same owner" not in " ".join(second.facts).lower()
    assert "common ownership" in second.hypotheses[0]
    assert "exchanges" in second.hypotheses[0]
    assert len(fake.calls) - used_after_first <= 4  # one holder + one upstream funder
    calls_after_second = len(fake.calls)
    again = graph.holder_graph(MINT, 3)
    assert again.status == "ok" and len(fake.calls) == calls_after_second  # index/cache path is stable


def test_holder_rate_limit_is_honest(fake):
    fake.fail_holders = True
    answer = graph.holder_graph(MINT)
    assert answer.status == "incomplete"
    assert answer.data["nodes"] == [] and answer.data["edges"] == []
    assert answer.data["coverage"]["traced"] == 0
    assert any("unavailable" in text for text in answer.limitations)
    calls = len(fake.calls)
    again = graph.holder_graph(MINT)
    assert again.cached and len(fake.calls) == calls


def test_provider_quota_stops_tracing(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "quota.db"))
    provider = FakeRPC(daily=6)
    set_router(Router(rpc_providers=[provider]))
    try:
        answer = graph.holder_graph(MINT, 3)
        assert answer.status == "incomplete"
        assert provider.budget.used()[0] <= 5  # 90% cutoff, no bypass
        assert not [e for e in answer.data["edges"] if e["kind"] == "funded"]
    finally:
        set_router(None)


def test_intent_routes_to_graph(fake):
    assert ask.classify(f"Are holders of {MINT} connected?")[0] == "holder_graph"
    assert ask.classify(f"Is {MINT} a sybil cluster?")[0] == "holder_graph"


def test_graph_route_shares_client_limit(fake, monkeypatch):
    from fastapi.testclient import TestClient
    import apps.api.chain_routes as routes
    from apps.api.server import APP

    monkeypatch.setattr(routes, "_limiter", ClientLimiter(per_window=2, window_s=60))
    client = TestClient(APP)
    codes = [client.get(f"/chain/graph/{MINT}", params={"max_holders": 2}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
