"""Read-only Brief 14 demo using the same chain tools as chat and /chain/launches."""
from __future__ import annotations

import time
import argparse
from pathlib import Path

import requests

from packages.chain import ask, context, forensics, helius_credits, index, live_launches, readable, store
from packages.chain.budget import today
from packages.chain.router import NoProvider, use_router

BONK = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"


def usage():
    rpc = dict(store.conn().execute("SELECT provider, SUM(calls) FROM usage WHERE day=? GROUP BY provider", (today(),)).fetchall())
    helius = helius_credits.status(refresh=False)["requests_today"]
    return rpc, helius


def direct_recent_pump_mint():
    """Small public-RPC probe if the route's two-transaction sample is empty."""
    try:
        with use_router(live_launches.feed_router()):
            signatures, _ = index.signatures(live_launches.PUMP_PROGRAM, limit=100)
            for item in signatures[:20]:
                if item.get("err") is not None:
                    continue
                tx, _, _ = index.get_tx(item["signature"])
                if not tx:
                    continue
                for mint in forensics._mints_created(tx):
                    if tx.get("blockTime") and 0 <= time.time() - tx["blockTime"] <= 86400:
                        return {"mint": mint, "time": tx["blockTime"], "source_tx": item["signature"]}
    except (NoProvider, KeyError, TypeError):
        return None
    return None


def main(launches_url: str | None = None, max_feed_checks: int = 5, young_mint: str | None = None):
    before_rpc, before_helius = usage()
    lines = ["", "# Brief 14: readable chain answers", "",
             "Live read-only replies. Incomplete results reflect source or lookup limits.", ""]
    context.remember("brief14-bonk", mint=BONK)
    for label, question in [("BONK top holders", "top 5 holders"),
                            ("BONK holder transactions", "top 5 holders and their recent transactions"),
                            ("BONK creator", "who created it?")]:
        answer = ask.ask(question, "brief14-bonk")
        reply = readable.telegram_text(answer) if answer.intent in {"holders", "holder_history"} else answer.summary
        print(f"{label}: [{answer.status}] {reply}", flush=True)
        lines += [f"## {label}", "", f"Q: {question}", "", f"SLAB [{answer.status}]:", "", reply, ""]
    feed = {}
    for attempt in range(max_feed_checks):
        if launches_url:
            try:
                feed = requests.get(launches_url, timeout=10).json()
            except (requests.RequestException, ValueError):
                feed = {}
        else:
            feed = live_launches.view(limit=20)
        if feed.get("launches"):
            break
        if attempt < max_feed_checks - 1:
            time.sleep(30)
    launches = feed.get("launches") or []
    young = next((row for row in launches if row.get("mint") and row.get("time") and
                  0 <= time.time() - row["time"] <= 86400), None)
    if young_mint and not young:
        young = {"mint": young_mint, "time": None}
    if not young:
        young = direct_recent_pump_mint()
    if young:
        mint = young["mint"]
        provenance = ("direct bounded Pump-program lookup after /chain/launches returned no candidates"
                      if young.get("source_tx") else
                      f"/chain/launches feed time: {young['time']}" if young["time"] else
                      "Mint supplied for the young-token demo; /chain/launches returned no candidates")
        lines += [f"## Recent pump.fun mint", "", f"Mint: `{mint}`. {provenance}.", ""]
        context.remember("brief14-young", mint=mint)
        for label, question in [("Creator", "who created it?"), ("Early buyers", "were there early buyers or snipers?")]:
            answer = ask.ask(question, "brief14-young")
            print(f"Young {label}: [{answer.status}] {answer.summary}", flush=True)
            lines += [f"### {label}", "", f"Q: {question}", "", f"SLAB [{answer.status}]: {answer.summary}", ""]
    else:
        lines += ["## Recent pump.fun mint from /chain/launches", "", "The sampled launch feed had no mint from the last 24 hours during this run.", ""]
        print("Young launch: feed had no mint from the last 24 hours", flush=True)
    after_rpc, after_helius = usage()
    calls = {key: after_rpc.get(key, 0) - before_rpc.get(key, 0) for key in after_rpc.keys() | before_rpc.keys()}
    lines += ["## Brief 14 provider calls used", "", f"- Helius requests: {after_helius - before_helius}"] + [
        f"- {name}: {count}" for name, count in sorted(calls.items())] + [""]
    path = Path("docs/CHAT-FOLLOWUPS.md")
    previous = path.read_text().split("\n# Brief 14: readable chain answers", 1)[0]
    path.write_text(previous + "\n".join(lines))
    print("Calls:", calls, "Helius requests:", after_helius - before_helius, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--launches-url", help="Existing read-only /chain/launches endpoint")
    parser.add_argument("--max-feed-checks", type=int, default=5)
    parser.add_argument("--young-mint", help="Recent mint if the sampled feed has no candidates")
    args = parser.parse_args()
    main(args.launches_url, max(1, min(args.max_feed_checks, 5)), args.young_mint)
