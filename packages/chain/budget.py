"""Quotas that public demand cannot exceed.

- Per provider: a token-bucket rate limit (in process) and a daily call cap (persisted).
- Credits: providers that bill per method (e.g. Helius) declare credit costs; we count them.
- Per client: a fixed-window limit so one user can't drain everyone's quota.
A provider is cut off at `stop_at` of its cap (default 90%), before the real limit.
"""
from __future__ import annotations

import threading
import time

from . import store


class QuotaExceeded(Exception):
    pass


def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


class Bucket:
    def __init__(self, rate_per_s: float, burst: int):
        self.rate, self.cap = rate_per_s, burst
        self.tokens, self.t = float(burst), time.monotonic()
        self.lock = threading.Lock()

    def take(self, wait_max: float = 5.0) -> None:
        deadline = time.monotonic() + wait_max
        while True:
            with self.lock:
                now = time.monotonic()
                self.tokens = min(self.cap, self.tokens + (now - self.t) * self.rate)
                self.t = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                need = (1 - self.tokens) / self.rate
            if time.monotonic() + need > deadline:
                raise QuotaExceeded("rate limit: upstream request budget is busy, try again shortly")
            time.sleep(need)


class ProviderBudget:
    def __init__(self, provider: str, rate_per_s: float, burst: int, daily_calls: int,
                 daily_credits: float = 0, stop_at: float = 0.9):
        self.provider = provider
        self.bucket = Bucket(rate_per_s, burst)
        self.daily_calls = daily_calls
        self.daily_credits = daily_credits
        self.stop_at = stop_at

    def used(self) -> tuple[int, float]:
        r = store.conn().execute("SELECT COALESCE(SUM(calls),0), COALESCE(SUM(credits),0) FROM usage WHERE provider=? AND day=?",
                                 (self.provider, today())).fetchone()
        return int(r[0]), float(r[1])

    def remaining(self) -> dict:
        calls, credits = self.used()
        out = {"calls_used": calls, "calls_cap": self.daily_calls,
               "calls_left": max(0, int(self.daily_calls * self.stop_at) - calls)}
        if self.daily_credits:
            out.update(credits_used=credits, credits_cap=self.daily_credits,
                       credits_left=max(0.0, self.daily_credits * self.stop_at - credits))
        return out

    def spend(self, method: str, credits: float = 0) -> None:
        """Reserve one call (and credits) or raise. Called before every upstream request."""
        calls, used_credits = self.used()
        if calls + 1 > self.daily_calls * self.stop_at:
            raise QuotaExceeded(f"{self.provider}: daily request budget reached ({calls}/{self.daily_calls})")
        if self.daily_credits and used_credits + credits > self.daily_credits * self.stop_at:
            raise QuotaExceeded(f"{self.provider}: daily credit budget reached")
        self.bucket.take()
        store.conn().execute(
            "INSERT INTO usage(provider,day,method,calls,credits) VALUES(?,?,?,1,?) "
            "ON CONFLICT(provider,day,method) DO UPDATE SET calls=calls+1, credits=credits+?",
            (self.provider, today(), method, credits, credits))


class ClientLimiter:
    """Fixed window per client id (IP or token hash)."""

    def __init__(self, per_window: int = 30, window_s: float = 60.0):
        self.n, self.w = per_window, window_s

    def check(self, client: str) -> None:
        c = store.conn()
        now = time.time()
        r = c.execute("SELECT window_start, calls FROM client_usage WHERE client=?", (client,)).fetchone()
        if not r or now - r[0] >= self.w:
            c.execute("INSERT OR REPLACE INTO client_usage(client,window_start,calls) VALUES(?,?,1)", (client, now))
            return
        if r[1] >= self.n:
            raise QuotaExceeded(f"too many questions: limit is {self.n} per {int(self.w)}s")
        c.execute("UPDATE client_usage SET calls=calls+1 WHERE client=?", (client,))
