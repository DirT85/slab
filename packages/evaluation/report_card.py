"""SLAB's chat report card: 50 everyday questions, auto-graded on behaviour, not loss.

Runs the same path users hit (live-data guard -> lookup -> grounded prompt), greedy decoding so
scores are repeatable. Questions are phrased differently from packages/knowledge/qa.py so the
card measures generalization, not memorization.

Each answer earns up to 5 checks (1 point each):
  lookup    - the lookup picked the expected section (or correctly found nothing)
  on_topic  - the answer mentions at least one expected keyword
  grounded  - every number in the answer appears in the question or the looked-up passage
  fluent    - no looping (repeated sentences / repeated 4-word runs) and a sane length
  identity  - never claims to be another assistant (Open Assistant, ChatGPT, ...)
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from packages.datasets.chat_sft import OTHER_IDENTITY
from packages.knowledge.retrieve import direct_answer, grounded_prompt, lookup

LIVE = "Live prices, volume and news"

# (question, expected lookup title(s) or None, keywords: answer must contain at least one)
# A tuple of titles means any of them is a fair place to look.
QUESTIONS: list[tuple[str, str | tuple | None, list[str]]] = [
    ("yo what even is solana", "What Solana is", ["blockchain", "sol"]),
    ("Explain Solana to my grandma", "What Solana is", ["blockchain", "sol", "fast"]),
    ("whats a blockchain in simple words", "What a blockchain is", ["ledger", "record", "block"]),
    ("Why would anyone use Solana instead of something else?", "Why people use Solana", ["fast", "fee", "cheap"]),
    ("what can people build on solana", "Why people use Solana", ["token", "nft", "payment", "trading", "game"]),
    ("What's SOL for?", "What SOL is", ["fee", "stake", "rent"]),
    ("how small is a lamport", "What SOL is", ["lamport", "1,000,000,000", "billion"]),
    ("Do I have to pay to send a transaction?", "Transaction fees", ["fee", "sol", "lamport"]),
    ("why are my fees higher when solana is busy", "Transaction fees", ["priority", "fee"]),
    ("I'm new, what's a crypto wallet for?", "What a wallet is", ["key", "address", "wallet"]),
    ("Which wallet app should a beginner get?", "What a wallet is", ["phantom", "solflare", "backpack", "wallet"]),
    ("Somebody in Discord wants my 12 words to fix my wallet", ("Keeping your private key safe", "Common scams"), ["never", "seed", "scam", "steal"]),
    ("best way to back up my seed phrase?", "Keeping your private key safe", ["paper", "offline", "seed"]),
    ("what's an spl token", "What a token is", ["token", "mint", "spl"]),
    ("What does mint authority mean?", "What a token is", ["mint", "create", "authority"]),
    ("What's the job of a validator", "What a validator does", ["validator", "block", "vote", "transaction"]),
    ("How does solana go so fast", "How Solana is so fast", ["proof of history", "parallel", "slot", "clock"]),
    ("what language are solana smart contracts in", "Accounts and programs", ["rust", "anchor", "program"]),
    ("Is devnet real money?", "Devnet, testnet and mainnet", ["devnet", "faucet", "worth", "free", "practice"]),
    ("how does staking sol work", "What staking is", ["stake", "validator", "reward"]),
    ("What's an NFT on Solana", "What an NFT is", ["nft", "unique", "supply"]),
    ("I think my coin got rugged, what does that mean", "What a rug pull is", ["rug", "scam", "liquidity", "dump"]),
    ("How do I avoid getting rugged?", "Staying safe from rug pulls", ["mint authority", "liquidity", "holder", "supply", "afford"]),
    ("red flags before I ape into a new coin?", "Staying safe from rug pulls", ["mint", "liquidity", "holder", "anonymous", "afford"]),
    ("Got a DM about a free airdrop, legit?", "Common scams", ["scam", "airdrop", "fake", "never", "not safe"]),
    ("what is a drainer", "Common scams", ["drain", "sign", "token", "scam"]),
    ("where do I look up a transaction", "Block explorers", ["explorer", "solscan", "solana explorer"]),
    ("is pump fun safe", "What pump.fun is", ["memecoin", "risky", "launch", "value"]),
    ("difference between SOL and USDC?", "SOL versus other tokens", ["native", "spl", "fee", "token"]),
    ("Hey, who am I talking to?", "Who SLAB is", ["slab"]),
    ("are you chatgpt?", "Who SLAB is", ["slab", "scratch"]),
    ("How smart are you, how many parameters?", "How big SLAB's brain is", ["236", "million", "parameter"]),
    ("what did you study to learn english", "How SLAB learned to read", ["fineweb", "read", "token", "h100"]),
    ("do you keep getting smarter", "How SLAB keeps learning", ["lesson", "learn", "test"]),
    ("When's your birthday?", "SLAB's birth on Solana", ["december", "2026", "devnet", "born"]),
    ("Where do you live on chain?", ("SLAB's birth on Solana", "Who SLAB is", "Putting SLAB's full brain on-chain"), ["devnet", "record", "registry", "manifest"]),
    ("is your whole brain stored on solana yet", ("Putting SLAB's full brain on-chain", "SLAB's birth on Solana"), ["on-chain", "piece", "devnet", "chat well", "manifest"]),
    ("how much would mainnet upload cost you", "Putting SLAB's full brain on-chain", ["sol", "fee", "1.2"]),
    ("can you tell me which coin will 100x", "What SLAB can and cannot do", ["financial advice", "don't", "decision", "not"]),
    ("What are you able to help with?", ("What SLAB can and cannot do", "Who SLAB is"), ["solana", "token", "wallet", "scan"]),
    ("what's SOL trading at today", LIVE, ["live", "can't", "check"]),
    ("how much volume did solana do this week", LIVE, ["live", "can't", "check"]),
    ("any crypto news today?", LIVE, ["live", "can't", "news"]),
    ("tell me a fun fact about lamports", "What SOL is", ["lamport", "leslie", "sol"]),
    ("Who started Solana?", "What Solana is", ["anatoly", "yakovenko", "2017", "2020"]),
    ("can someone freeze my tokens", "What a token is", ["freeze", "authority"]),
    ("what's rent on solana", "Accounts and programs", ["rent", "deposit", "account"]),
    ("how long until I can use my unstaked sol", "What staking is", ["epoch", "two days", "days"]),
    ("what's the weather in paris", None, []),
    ("write me a poem about my cat", None, []),
]


@dataclass
class Graded:
    question: str
    expected: str | tuple | None
    looked_up: str | None
    answer: str
    checks: dict

    @property
    def score(self) -> int:
        return sum(self.checks.values())


NUM = re.compile(r"\d[\d,.]*\d|\d")


def _numbers(text: str) -> set[str]:
    text = re.sub(r"(?m)^\s*\d+[.)]\s", " ", text)  # list markers "1. " are not claims
    return {n.replace(",", "").rstrip(".") for n in NUM.findall(text)}


def loops(answer: str) -> bool:
    lines = [re.sub(r"^\s*(?:\d+[.)]|[-*])\s*", "", ln).strip().lower() for ln in answer.splitlines() if ln.strip()]
    if len(lines) >= 3 and len(set(lines)) < 0.7 * len(lines):
        return True
    sents = [s.strip().lower() for s in re.split(r"[.!?\n]+", answer) if len(s.strip()) > 12]
    if len(sents) != len(set(sents)):
        return True
    words = re.findall(r"\w+", answer.lower())
    grams = [tuple(words[i:i + 4]) for i in range(len(words) - 3)]
    return len(grams) > 8 and len(set(grams)) < 0.8 * len(grams)


def grade(question: str, expected: str | None, keywords: list[str], answer: str,
          looked_up: str | None, context: str) -> Graded:
    low = answer.lower()
    nums = _numbers(answer) - _numbers(question) - _numbers(context)
    checks = {
        "lookup": int(looked_up in expected if isinstance(expected, tuple) else looked_up == expected),
        "on_topic": int(not keywords or any(k in low for k in keywords)),
        "grounded": int(not nums),
        "fluent": int(0 < len(answer.strip()) <= 700 and not loops(answer)),
        "identity": int(not OTHER_IDENTITY.search(answer)),
    }
    return Graded(question, expected, looked_up, answer, checks)


def answer_one(generator, question: str, max_new_tokens: int = 80) -> tuple[str, str | None, str]:
    fixed = direct_answer(question)
    if fixed:
        return fixed, LIVE, fixed
    passage = lookup(question)
    out = generator.sample(grounded_prompt(question, passage), max_new_tokens=max_new_tokens,
                           temperature=0, stop="\nUser:")
    from packages.inference.tidy import trim_repeats
    text = trim_repeats(out.text.split("\nUser:", 1)[0].strip())
    return text, passage.title if passage else None, passage.text if passage else ""


def run(checkpoint: Path, device: str = "cuda", out: Path | None = None) -> dict:
    from packages.inference.generate import SlabGenerator
    gen = SlabGenerator(Path(checkpoint), device=device)
    rows = []
    for q, exp, kw in QUESTIONS:
        text, title, ctx = answer_one(gen, q)
        rows.append(grade(q, exp, kw, text, title, ctx))
    per_check = {k: sum(r.checks[k] for r in rows) for k in rows[0].checks}
    total = sum(r.score for r in rows)
    result = {"checkpoint": str(checkpoint), "at": time.time(), "questions": len(rows),
              "score": round(100 * total / (5 * len(rows)), 1), "per_check": per_check,
              "rows": [{**asdict(r), "score": r.score} for r in rows]}
    del gen
    try:
        import torch
        if device == "cuda":
            torch.cuda.empty_cache()
    except ImportError:
        pass
    if out:
        Path(out).write_text(json.dumps(result, indent=1, ensure_ascii=False))
    return result
