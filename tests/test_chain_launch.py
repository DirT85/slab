"""Launch timeline and signal tests with a quota-managed fake RPC provider."""
import threading

import pytest

from packages.chain import ask, launch
from packages.chain.budget import ClientLimiter, ProviderBudget
from packages.chain.providers.base import Declaration, UpstreamError
from packages.chain.router import Router, set_router

MINT = "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"
BUYERS = ["CXozChZgj5SB6vPnEYpjUaY8UW3ME86W7He4Bxy3j3dz",
          "8Xcz87qtNLvt8KrAmh7dh1iZRJTuXoU8gwhVvFuqJcRv",
          "Cws5UKR42wbok7PJ4pwYhSX7kGwVbkgdbP2sjhJKcE7f"]
FUNDER = "E6wyjYv8BL8CwfcbxNPuSmA9kgqfEfP8NvbdUSUeCsDF"
CREATOR = "D8RW4qhU9pXrjFZk1DVJyzBbcYxMvHqXePDuTB3L9vkX"
SYS = "11111111111111111111111111111111"
TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
MINT_SIGS = ["EXIT", "BUY-C", "BUY-AB", "CREATE"]  # RPC newest first


def balance(owner, amount):
    return {"owner": owner, "mint": MINT, "uiTokenAmount": {"uiAmountString": str(amount)}}


def token_tx(sig):
    if sig == "CREATE":
        slot, pre, post = 10, [], [balance(CREATOR, 1000)]
        instructions = [{"programId": TOKEN, "parsed": {"type": "initializeMint2", "info": {"mint": MINT}}}]
    elif sig == "BUY-AB":
        slot, pre, post, instructions = 10, [], [balance(BUYERS[0], 100), balance(BUYERS[1], 50)], []
    elif sig == "BUY-C":
        slot, pre, post, instructions = 11, [], [balance(BUYERS[2], 25)], []
    else:
        slot, pre, post, instructions = 12, [balance(BUYERS[0], 100)], [balance(BUYERS[0], 60)], []
    return {"slot": slot, "blockTime": 1_765_000_000 + slot,
            "transaction": {"message": {"accountKeys": [{"pubkey": CREATOR}, {"pubkey": MINT}],
                                        "instructions": instructions}},
            "meta": {"fee": 5000, "err": None, "innerInstructions": [],
                     "preTokenBalances": pre, "postTokenBalances": post}}


def funding_tx(sig):
    destination = sig[5:]
    source = CREATOR if destination == BUYERS[2] else FUNDER
    return {"slot": 1, "blockTime": 1_764_999_000,
            "transaction": {"message": {"accountKeys": [{"pubkey": source}, {"pubkey": destination}],
                                        "instructions": [{"programId": SYS, "parsed": {"type": "transfer", "info": {
                                            "source": source, "destination": destination, "lamports": 20_000_000}}}]}},
            "meta": {"fee": 5000, "err": None, "innerInstructions": [],
                     "preTokenBalances": [], "postTokenBalances": []}}


class FakeRPC:
    def __init__(self, daily=100, fail_tx=None):
        self.declaration = Declaration("launch_fake", "rpc", ["getSignaturesForAddress", "getTransaction", "getTokenSupply"],
                                       "test", "free", "", "", "", "", "none")
        self.budget = ProviderBudget("launch_fake", rate_per_s=1000, burst=1000, daily_calls=daily)
        self.calls = []
        self.fail_tx = fail_tx
        self.lock = threading.Lock()

    def supports(self, method):
        return method in self.declaration.methods

    def status(self):
        return {"declaration": {"name": "launch_fake"}, "usage_today": self.budget.remaining()}

    def call(self, method, params=None):
        self.budget.spend(method)
        with self.lock:
            self.calls.append((method, params))
        if method == "getSignaturesForAddress":
            address = params[0]
            sigs = MINT_SIGS if address == MINT else ["FUND-" + address] if address in BUYERS else ["CREATOR-HISTORY"]
            return [{"signature": sig, "blockTime": 1_765_000_000, "slot": 10, "err": None} for sig in sigs]
        if method == "getTokenSupply":
            return {"value": {"uiAmountString": "1000"}}
        if method == "getTransaction":
            sig = params[0]
            if sig == self.fail_tx:
                raise UpstreamError("getTransaction: HTTP 429")
            if sig in MINT_SIGS:
                return token_tx(sig)
            if sig.startswith("FUND-"):
                return funding_tx(sig)
            return {"slot": 2, "blockTime": 1_765_000_002,
                    "transaction": {"message": {"accountKeys": [{"pubkey": CREATOR}], "instructions": []}},
                    "meta": {"fee": 5000, "err": None, "innerInstructions": [],
                             "preTokenBalances": [], "postTokenBalances": []}}
        raise AssertionError(method)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "launch.db"))
    provider = FakeRPC()
    set_router(Router(rpc_providers=[provider]))
    yield provider
    set_router(None)


def test_signals_resume_and_evidence(fake):
    first = launch.early_buyers(MINT, first_n_tx=4)
    assert first.status == "incomplete" and first.data["coverage"]["buyers_traced"] == 2
    assert first.data["coverage"]["buyers_untraced"] == 1
    assert first.data["coverage"]["transactions_decoded"] == 4
    assert len(first.data["timeline"]) == 3  # creation allocation excluded
    second = launch.early_buyers(MINT, first_n_tx=4)
    assert second.status == "ok"
    kinds = {s["kind"] for s in second.data["signals"]}
    assert kinds == {"same_slot", "shared_funder", "creator_funded", "concentration", "early_exit"}
    assert second.data["creation_slot"] == 10
    assert [r["retained_pct"] for r in second.data["timeline"]] == [60, 100, 100]
    assert all(s["evidence"] and all(e["link"].startswith("https://solscan.io/tx/") for e in s["evidence"])
               for s in second.data["signals"])
    assert second.data["timeline"][0]["flags"] == ["later decrease", "creation slot", "shared funder", "same slot"]
    assert second.data["timeline"][2]["flags"] == ["creator funded"]
    assert "17.5000%" in next(s["hypothesis"] for s in second.data["signals"] if s["kind"] == "concentration")
    assert "common ownership" in " ".join(second.hypotheses)
    assert not any("same owner" in f.lower() or "criminal" in f.lower() for f in second.facts)
    calls = len(fake.calls)
    again = launch.early_buyers(MINT, first_n_tx=4)
    assert again.status == "ok" and len(fake.calls) == calls  # index and cache, no repeat upstream work


def test_rate_limited_transaction_reports_exact_prefix(fake):
    fake.fail_tx = "BUY-C"
    answer = launch.early_buyers(MINT, first_n_tx=4)
    assert answer.status == "incomplete"
    assert answer.data["coverage"]["transactions_decoded"] == 2
    assert answer.data["coverage"]["buyers"] == 2
    assert not any(s["kind"] == "early_exit" for s in answer.data["signals"])
    assert any("HTTP 429" in limit for limit in answer.limitations)


def test_provider_budget_and_intent(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "quota.db"))
    provider = FakeRPC(daily=4)
    set_router(Router(rpc_providers=[provider]))
    try:
        answer = launch.early_buyers(MINT, first_n_tx=4)
        assert answer.status == "incomplete"
        assert provider.budget.used()[0] <= 3  # 90% stop point
        assert answer.data["coverage"]["transactions_decoded"] <= 1
        assert ask.classify(f"Was {MINT} bundled?")[0] == "launch_early_buyers"
        assert ask.classify(f"Did snipers buy {MINT}?")[0] == "launch_early_buyers"
    finally:
        set_router(None)


def test_launch_route_is_client_limited(fake, monkeypatch):
    from fastapi.testclient import TestClient
    import apps.api.chain_routes as routes
    from apps.api.server import APP

    monkeypatch.setattr(routes, "_limiter", ClientLimiter(per_window=2, window_s=60))
    client = TestClient(APP)
    codes = [client.get(f"/chain/launch/{MINT}", params={"first_n_tx": 4}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
