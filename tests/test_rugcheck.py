"""Offline scorecard checks through a fake router and bounded chain calls."""
from __future__ import annotations

import re
import time

import pytest
from fastapi.testclient import TestClient

from apps.api import chain_routes, server
from packages.chain import ask, cache, forensics, launch, rugcheck, store
from packages.chain.result import Answer, Evidence, account_link, tx_link
from packages.chain.router import NoProvider, set_router

MINT = "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"
CREATOR = "CXozChZgj5SB6vPnEYpjUaY8UW3ME86W7He4Bxy3j3dz"
POOL = "8Xcz87qtNLvt8KrAmh7dh1iZRJTuXoU8gwhVvFuqJcRv"


class FakeRouter:
    def __init__(self, mint_authority=None, freeze_authority=None, extensions=None, holdings="50"):
        self.calls = []
        self.market = self
        self.ma, self.fa, self.extensions, self.holdings = mint_authority, freeze_authority, extensions, holdings

    def rpc_call(self, method, params=None):
        self.calls.append(method)
        if method == "getAccountInfo":
            info = {"mintAuthority": self.ma, "freezeAuthority": self.fa, "decimals": 6, "supply": "1000000000"}
            if self.extensions is not None:
                info["extensions"] = self.extensions
            return {"value": {"owner": "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb" if self.extensions is not None else "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
                              "data": {"parsed": {"type": "mint", "info": info}}}}, "fake_rpc"
        if method == "getTokenAccountsByOwner":
            if self.holdings is None:
                raise NoProvider("owner accounts unavailable")
            return {"value": [{"pubkey": CREATOR, "account": {"data": {"parsed": {"info": {
                "tokenAmount": {"amount": self.holdings, "decimals": 0}}}}}}]}, "fake_rpc"
        raise AssertionError(method)

    def token_pairs(self, mint):
        return []


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "rug.db"))
    cache.clear_memory()
    router = FakeRouter()
    set_router(router)
    def report(_):
        return Answer("report", "token_report", "ok", "", data={"supply": "1000", "holders": [
            {"token_account": POOL, "owner": POOL, "amount": "800"},
            {"token_account": CREATOR, "owner": CREATOR, "amount": "100"}]})
    def origin(_, scan_limit=1):
        return Answer("origin", "token_origin", "ok", "", facts=[f"Mint initialized; fee paid by {CREATOR}."],
                      evidence=[Evidence("tx", "sig", tx_link("sig"))], data={"creator": CREATOR})
    def early(_, first_n_tx=12):
        return Answer("early", "launch_early_buyers", "ok", "", data={"signals": []})
    def market(_):
        return Answer("market", "market", "ok", "", evidence=[Evidence("api", POOL, "https://dexscreener.com/solana/x")],
                      data={"pairs": [{"pair": POOL, "liquidity_usd": 100_000,
                                       "created": (time.time() - 72 * 3600) * 1000}]})
    monkeypatch.setattr(forensics, "token_report", report)
    monkeypatch.setattr(forensics, "token_origin", origin)
    monkeypatch.setattr(launch, "early_buyers", early)
    monkeypatch.setattr(forensics, "market", market)
    yield router
    set_router(None)


def _signals(answer):
    return {s["name"]: s for s in answer.data["signals"]}


def test_ok_signals_and_pool_exclusion(setup):
    a = rugcheck.rug_check(MINT)
    s = _signals(a)
    assert all(x["status"] == "ok" for x in s.values())
    assert "10.00%" in s["top10_share"]["line"]  # 80% known pair excluded
    assert a.summary == "0 risk signals, 0 caution signals."
    assert a.data["calls"]["rpc"] <= rugcheck.RPC_CAP
    assert all(x["evidence"] for x in s.values())


def test_risk_and_caution_paths(setup, monkeypatch):
    setup.ma = CREATOR
    setup.fa = CREATOR
    setup.holdings = "500"
    monkeypatch.setattr(forensics, "token_report", lambda _: Answer("r", "token_report", "ok", "", data={
        "supply": "1000", "holders": [{"token_account": CREATOR, "owner": CREATOR, "amount": "800"}]}))
    monkeypatch.setattr(launch, "early_buyers", lambda *a, **k: Answer("e", "launch_early_buyers", "ok", "",
        data={"signals": [{"kind": "shared_funder", "wallets": [CREATOR, POOL, MINT],
                            "evidence": [{"kind": "tx", "ref": "sig", "link": tx_link("sig") }]}]}))
    monkeypatch.setattr(forensics, "market", lambda _: Answer("m", "market", "ok", "", data={"pairs": [{
        "pair": POOL, "liquidity_usd": 5000, "created": (time.time() - 3600) * 1000}]}))
    s = _signals(rugcheck.rug_check(MINT))
    for name in ("mint_authority", "freeze_authority", "top10_share", "creator_holdings",
                 "early_shared_funder", "liquidity", "pair_age"):
        assert s[name]["status"] == "risk", name
    setup.ma = setup.fa = None
    setup.holdings = "100"
    store.conn().execute("DELETE FROM cache")
    cache.clear_memory()
    monkeypatch.setattr(forensics, "token_report", lambda _: Answer("r", "token_report", "ok", "", data={
        "supply": "1000", "holders": [{"token_account": CREATOR, "owner": CREATOR, "amount": "500"}]}))
    monkeypatch.setattr(launch, "early_buyers", lambda *a, **k: Answer("e", "launch_early_buyers", "ok", "",
        data={"signals": [{"kind": "shared_funder", "wallets": [CREATOR, POOL]}]}))
    monkeypatch.setattr(forensics, "market", lambda _: Answer("m", "market", "ok", "", data={"pairs": [{
        "pair": POOL, "liquidity_usd": 30_000, "created": (time.time() - 12 * 3600) * 1000}]}))
    s = _signals(rugcheck.rug_check(MINT))
    assert all(s[n]["status"] == "caution" for n in ("top10_share", "creator_holdings", "early_shared_funder", "liquidity", "pair_age"))


def test_unknown_paths_and_token2022_extensions(setup, monkeypatch):
    setup.extensions = [{"extension": "transferFeeConfig", "state": {"newerTransferFee": {"transferFeeBasisPoints": 150}}},
                        {"extension": "permanentDelegate", "state": {"delegate": CREATOR}},
                        {"extension": "transferHook", "state": {"programId": POOL}}]
    setup.holdings = None
    monkeypatch.setattr(forensics, "token_report", lambda _: Answer("r", "token_report", "incomplete", "", data={"holders": [], "supply": "1000"}))
    monkeypatch.setattr(forensics, "token_origin", lambda *a, **k: Answer("o", "token_origin", "incomplete", "", data={}))
    monkeypatch.setattr(launch, "early_buyers", lambda *a, **k: Answer("e", "launch_early_buyers", "incomplete", "", data={"signals": []}))
    monkeypatch.setattr(forensics, "market", lambda _: Answer("m", "market", "unavailable", "", data={}))
    a = rugcheck.rug_check(MINT)
    s = _signals(a)
    assert all(s[n]["status"] == "risk" for n in ("transfer_fee", "permanent_delegate", "transfer_hook"))
    assert all(s[n]["status"] == "unknown" for n in ("top10_share", "creator_holdings", "early_shared_funder", "liquidity", "pair_age"))
    setup.extensions = []
    store.conn().execute("DELETE FROM cache")
    cache.clear_memory()
    assert all(_signals(rugcheck.rug_check(MINT))[n]["status"] == "ok" for n in ("transfer_fee", "permanent_delegate", "transfer_hook"))


def test_missing_extension_data_and_nonmint_are_unknown(setup, monkeypatch):
    monkeypatch.setattr(forensics, "account_kind", lambda _: {"kind": "mint", "program": "Token-2022", "parsed": {}})
    s = _signals(rugcheck.rug_check(MINT))
    assert all(s[n]["status"] == "unknown" for n in ("transfer_fee", "permanent_delegate", "transfer_hook"))
    monkeypatch.setattr(forensics, "account_kind", lambda _: {"kind": "wallet"})
    a = rugcheck.rug_check(MINT)
    assert a.status == "unavailable"
    assert len(a.data["signals"]) == 10
    assert all(s["status"] == "unknown" for s in a.data["signals"])


def test_hard_call_cap_and_no_helius(setup, monkeypatch):
    monkeypatch.delenv("SLAB_HELIUS_KEY", raising=False)
    monkeypatch.delenv("SLAB_HELIUS_OPT_IN", raising=False)
    def expensive(_):
        for _ in range(50):
            try:
                rugcheck.get_router().rpc_call("getTokenAccountsByOwner", [CREATOR])
            except NoProvider:
                break
        return Answer("r", "token_report", "incomplete", "", data={"supply": "1000", "holders": []})
    monkeypatch.setattr(forensics, "token_report", expensive)
    a = rugcheck.rug_check(MINT)
    assert len(setup.calls) == rugcheck.RPC_CAP
    assert a.data["calls"]["rpc"] == rugcheck.RPC_CAP
    assert _signals(a)["top10_share"]["status"] == "unknown"


@pytest.mark.parametrize("phrase", ["rug check", "is", "check token"])
def test_routing_and_no_accusations(setup, phrase):
    q = f"{phrase} {MINT}" if phrase != "is" else f"is {MINT} safe"
    assert ask.classify(q) == ("rug_check", MINT)
    a = ask.ask(q)
    assert a.intent == "rug_check"
    text = " ".join([a.summary, *a.facts, *a.hypotheses, *(s["line"] for s in a.data["signals"])]).lower()
    assert not re.search(r"\b(scam|rug|fraud|criminal|thief)\b", text)


def test_endpoint_scorecard(setup):
    r = TestClient(server.APP).get(f"/chain/token/{MINT}/rug-check")
    assert r.status_code == 200
    assert r.json()["intent"] == "rug_check"
    assert len(r.json()["data"]["signals"]) == 10


@pytest.fixture
def scan_client(api_app, monkeypatch):
    monkeypatch.setattr(chain_routes, "_limiter", chain_routes.ClientLimiter())
    return api_app


def test_scan_resolves_mint_without_history_and_defers_deep_reads(scan_client, setup, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("quick scan should not trace launch or creator history")

    monkeypatch.setattr(forensics, "token_origin", unexpected)
    monkeypatch.setattr(launch, "early_buyers", unexpected)
    info = scan_client.get(f"/chain/account/{MINT}").json()
    assert info["kind"] == "mint" and info["supply"] == "1000000000"
    data = scan_client.get(f"/chain/token/{MINT}/rug-check?quick=true").json()["data"]
    assert data["top10_pct"] == 10
    assert data["pair"]["liquidity_usd"] == 100_000
    assert "early_shared_funder" not in {s["name"] for s in data["signals"]}
    assert scan_client.get("/chain/account/invalid").status_code == 400


def test_scan_wallet_balance_without_activity(scan_client, monkeypatch):
    monkeypatch.setattr(forensics, "account_kind", lambda _: {"kind": "wallet", "lamports": 123456789})
    info = scan_client.get(f"/chain/account/{CREATOR}").json()
    assert info["kind"] == "wallet" and info["lamports"] == 123456789 and info["supply"] is None


def test_token_moves_filters_other_assets_and_failed_transactions(scan_client, setup, monkeypatch):
    def signatures(address, limit):
        assert address == MINT and limit == 6
        return [{"signature": "failed", "err": True}, {"signature": "ok"}, {"signature": "missing"}], "rpc"

    def tx(sig):
        assert sig != "failed"
        if sig == "missing":
            raise NoProvider("quota")
        return {}, {"err": False, "token_changes": [(CREATOR, MINT, "-3"), (POOL, MINT, "3"),
                                                    (CREATOR, POOL, "7")]}, "local_index"

    monkeypatch.setattr(forensics, "signatures", signatures)
    monkeypatch.setattr(forensics, "get_tx", tx)
    result = scan_client.get(f"/chain/token/{MINT}/moves").json()
    assert result["status"] == "incomplete"
    assert [(m["wallet"], m["delta"]) for m in result["data"]["moves"]] == [(CREATOR, "-3"), (POOL, "3")]
