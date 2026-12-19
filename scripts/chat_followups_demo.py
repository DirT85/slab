"""Run bounded read-only mainnet chat demonstrations and write the observed replies."""
from __future__ import annotations

from packages.chain import ask, context, store
from packages.chain.budget import today

MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"  # BONK
SESSION = "read-only-demo"
QUESTIONS = [
    ("Top holders", "top 5 holders"),
    ("Top ten percentage", "what percent do top 10 holders have?"),
    ("Holder transactions", "top holder recent transactions"),
    ("Creator and other tokens", "who created it and what other tokens did they make?"),
    ("Creator balance", "is the creator still holding?"),
    ("Authorities", "mint and freeze authority status"),
    ("Market", "price liquidity market cap and 24h volume"),
    ("Early buyers", "were there snipers or bundles?"),
    ("Connected holders", "are holders connected by the same funder?"),
    ("Bubble map", "show a bubble map"),
    ("First SOL", "where did this wallet get its first SOL?"),
    ("Wallet holdings", "what are this wallet's biggest holdings?"),
    ("Safety", "is it safe?"),
    ("Network TPS", "network TPS"),
    ("DEX volume", "solana volume today"),
]


def usage():
    return dict(store.conn().execute("SELECT provider, SUM(calls) FROM usage WHERE day=? GROUP BY provider", (today(),)).fetchall())


def main():
    before = usage()
    context.remember(SESSION, mint=MINT)
    lines = ["# Chat follow-ups: live read-only demo", "", f"Mainnet mint: BONK `{MINT}`.",
             "Replies below were produced by chain tools; unavailable means the source did not return enough data.", ""]
    for label, question in QUESTIONS:
        if label == "First SOL":
            wallet = context.get(SESSION).holders[0].get("owner") if context.get(SESSION).holders else None
            if wallet:
                context.remember(SESSION, wallet=wallet)
        try:
            answer = ask.ask(question, SESSION)
            reply = answer.summary.replace("\n", " | ")
            status = answer.status
        except Exception as exc:
            status, reply = "unavailable", f"Tool error: {type(exc).__name__}"
        print(f"{label}: [{status}] {reply}", flush=True)
        lines.extend([f"## {label}", "", f"Q: {question}", "", f"SLAB [{status}]: {reply}", ""])
    after = usage()
    calls = {provider: after.get(provider, 0) - before.get(provider, 0) for provider in after.keys() | before.keys()}
    lines.extend(["## Provider calls used", ""] + [f"- {provider}: {count}" for provider, count in sorted(calls.items())])
    from pathlib import Path
    Path("docs/CHAT-FOLLOWUPS.md").write_text("\n".join(lines) + "\n")
    print("Calls:", calls, flush=True)


if __name__ == "__main__":
    main()
