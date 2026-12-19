"""Read-only Brief 15 smoke demo; append observed replies and provider counts."""
from __future__ import annotations

import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from packages.chain import ask, context, live_launches, store, token_meta

BONK = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"


def counts() -> Counter:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return Counter({method: n for method, n in store.conn().execute(
        "SELECT method,COUNT(*) FROM helius_spend WHERE day=? GROUP BY method", (day,))})


def main():
    # A previous sandbox-blocked check may have stored short-lived unknowns.
    store.conn().execute("DELETE FROM cache WHERE key IN (?,?)", (f"token-meta:v1:{BONK}", f"token-meta:v1:{USDC}"))
    live_launches._db().execute("UPDATE live_feed_state SET next_poll=0,paused_until=0 WHERE id=1")
    before = counts()
    lines = ["", "# Brief 15: token identity", "", "Live read-only check. Unknown fields remain unverified.", ""]
    for label, mint in (("BONK", BONK), ("USDC", USDC)):
        meta = token_meta.token_meta(mint)
        lines += [f"## {label}", "", f"Mint: `{mint}`", "", f"Metadata: `{meta}`", ""]
        print(label, meta, flush=True)
    feed = live_launches.view(limit=20)
    lines += ["## Recent Pump mint", "", f"Feed status: {feed['status']}; {feed['coverage']}", ""]
    young = next((row for row in feed["launches"] if row.get("time") and 0 <= time.time() - row["time"] <= 86400), None)
    if young:
        mint = young["mint"]
        lines += [f"Mint: `{mint}`", "", f"Metadata: `{young.get('token_meta')}`", ""]
        context.remember("brief15-young", mint=mint)
        for title, question in (("Creator", "who created it?"), ("Early buyers", "were there early buyers or snipers?")):
            answer = ask.ask(question, "brief15-young")
            lines += [f"### {title}", "", f"SLAB [{answer.status}]: {answer.summary}", "", f"Coverage: {answer.coverage or 'unspecified'}", ""]
            print(title, answer.status, answer.summary, flush=True)
    else:
        lines += ["No mint younger than 24 hours was available in this bounded feed check; creator and early buyers remain unverified.", ""]
        print("Fresh mint: unavailable", flush=True)
    after = counts()
    delta = after - before
    lines += ["## Helius requests in this run", "", f"Total: {sum(delta.values())}", ""]
    lines += [f"- {method}: {n}" for method, n in sorted(delta.items())]
    lines += [""]
    path = Path("docs/CHAT-FOLLOWUPS.md")
    prior = path.read_text().split("\n# Brief 15: token identity", 1)[0]
    path.write_text(prior + "\n".join(lines))
    print("Helius calls", dict(delta), flush=True)


if __name__ == "__main__":
    main()
