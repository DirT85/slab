"""Read-only Helius fallback and holder API, gated by a shared credit ledger."""
from __future__ import annotations

import os
import re
import time

import requests

from ..helius_credits import HeliusBudget, cost
from .base import Declaration, UpstreamError
from .solana_rpc import METHODS, SolanaRPC


KEY_FILE_DEFAULT = "~/.config/slab/helius.key"


def _key() -> str:
    k = os.environ.get("SLAB_HELIUS_KEY", "").strip()
    if k:
        return k if os.environ.get("SLAB_HELIUS_OPT_IN") == "1" else ""
    path = os.path.expanduser(os.environ.get("SLAB_HELIUS_KEY_FILE", KEY_FILE_DEFAULT))
    try:
        if os.stat(path).st_mode & 0o077:  # refuse a key file others can read
            return ""
        raw = open(path).read().strip()
    except OSError:
        return ""
    # accept a pasted endpoint URL too: https://mainnet.helius-rpc.com/?api-key=KEY
    m = re.search(r"api-key=([A-Za-z0-9-]+)", raw)
    return m.group(1) if m else raw


def opted_in() -> bool:
    return bool(_key())


class HeliusOptional(SolanaRPC):
    def __init__(self):
        key = _key()
        super().__init__(url=f"https://mainnet.helius-rpc.com/?api-key={key}" if key else "about:blank", name="helius_optional")
        on = opted_in()
        self.declaration = Declaration(
            name="helius_optional", kind="rpc", methods=[*METHODS, "getTokenAccounts", "getAsset", "getAssetBatch", "getTransactionsForAddress"] if on else [],
            historical_coverage="archival RPC and one-page DAS token holder snapshots", pricing="existing account credits; no upgrades",
            request_limits="SLAB caps all processes at configurable 3 req/s", monthly_limits="SLAB allocates 300,000 credits/month and 10,000/day by default",
            freshness="live", license="Helius ToS", auth="API key (server-side only)", enabled=on,
            notes="Native RPC first; Helius for missing methods or materially better holder coverage. Hard credit cutoff.",
        )
        self.budget = HeliusBudget()

    def call(self, method: str, params: list | dict | None = None):
        if method not in {"getTokenAccounts", "getAsset", "getAssetBatch", "getTransactionsForAddress"}:
            return super().call(method, params)
        if not self.supports(method):
            raise PermissionError("Helius data method unavailable")
        self._id += 1
        response = self.http(method, self.url, json={"jsonrpc": "2.0", "id": self._id,
                                                     "method": method, "params": params or {}})
        body = response.json()
        if "error" in body:
            raise UpstreamError(f"{method}: Helius returned an RPC error")
        return body.get("result")

    def http(self, method, url, **kw):
        if not opted_in():
            raise PermissionError("Helius is disabled (owner has not opted in)")
        # Provider.http includes request exception text in health/error; that text can
        # contain the API key in the URL, so Helius keeps a sanitized implementation.
        params = (kw.get("json") or {}).get("params")
        for attempt in range(2):
            self.budget.spend(method, cost(method, params))
            started = time.time()
            try:
                response = self.session.request("POST" if "json" in kw else "GET", url, timeout=20, **kw)
            except requests.RequestException:
                self._record(False, started, "network error")
                if attempt:
                    raise UpstreamError("helius_optional: network error") from None
            else:
                self._record(response.ok, started, "" if response.ok else f"HTTP {response.status_code}")
                if response.ok:
                    return response
                if response.status_code != 429 and response.status_code < 500:
                    raise UpstreamError(f"helius_optional: HTTP {response.status_code}")
                if attempt:
                    raise UpstreamError(f"helius_optional: HTTP {response.status_code}")
            time.sleep(1)
        raise UpstreamError("helius_optional: request failed")

    def status(self) -> dict:
        s = super().status()
        s["declaration"].pop("url", None)
        return s  # never includes the key: url isn't part of the declaration
