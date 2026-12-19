"""Tiny BM25 lookup over SLAB facts and the local Solana docs. No network, no extra deps."""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from packages.common import DATA_DIR

FACTS_DIR = Path(__file__).parent / "facts"
DOC_SETS = {"solana_docs": "Anza / Solana docs", "solana_dev_guides": "Solana developer guides",
            "spl_token_docs": "SPL Token docs", "anchor_docs": "Anchor docs"}
STOP = set("""a an the is are was were be been of to in on for and or with what who whom how why when where
which do does did can could i you me my your it its this that these those about tell explain please
give some any s t im hi hello hey use used using get there their they them as at by from into not no
whats word words yo even really actually mean means job fun fact facts thing things stuff kind just like know want""".split())
WORD = re.compile(r"[a-z0-9]+")
FACT_BOOST = 2.0  # the hand-checked facts beat raw developer docs on ties
CHUNK_CHARS = 700


@dataclass(frozen=True)
class Passage:
    title: str
    source: str
    text: str
    kind: str  # "facts" | "docs"
    keys: str = ""  # extra searchable text (practice questions), never shown or fed to the model


SELF = {"your", "yourself", "yours", "slab"}  # questions about SLAB itself
ABOUT_YOU = re.compile(r"\bwhat (?:all |else |things )?(?:can|could|do) you do\b|\bwhat are you (?:for|good at|able)\b|\b(?:are|were|did|have|do) you\b|\byou (?:are|were|born|made|live)\b|\bwho\b.*\byou\b", re.I)


# everyday / crypto-slang words -> words the facts actually use (query side only)
SYNONYMS = {
    "rugged": "rug pull", "rugpull": "rug pull", "ape": "buying new token", "aping": "buying new token",
    "seed": "seed phrase", "12": "seed phrase", "24": "seed phrase", "recovery": "seed phrase",
    "birthday": "born birth", "age": "born birth", "old": "born birth",
    "english": "read learned", "study": "learned read", "studied": "learned read",
    "contract": "program", "contracts": "program", "coin": "token", "coins": "token", "memecoin": "token",
    "dm": "scam direct message", "dms": "scam direct message", "discord": "scam direct message",
    "legit": "scam safe", "airdrop": "scam airdrop", "100x": "financial advice buy", "moon": "financial advice buy",
    "founded": "created whitepaper", "founder": "created whitepaper", "started": "created whitepaper launched",
    "parameters": "parameter big", "smart": "big parameter", "help": "can do",
    "grandma": "simply", "avoid": "staying safe", "flags": "staying safe check before buying", "small": "smallest unit", "busy": "priority fee", "pay": "fee", "send": "transaction fee",
    "lookup": "explorer", "look": "explorer", "unstaked": "unstaking staking", "unstake": "unstaking staking",
    "freeze": "freeze authority", "build": "used apps", "anyone": "people", "instead": "why people",
}


def _stem(w: str) -> str:
    for suf, keep in (("ing", 5), ("ed", 4), ("es", 5), ("s", 4)):
        if len(w) > keep and w.endswith(suf) and not w.endswith("ss"):
            return w[: -len(suf)]
    return w


def _words(text: str, query: bool = False) -> list[str]:
    out = []
    if query:
        text = text + " " + " ".join(SYNONYMS[w] for w in WORD.findall(text.lower()) if w in SYNONYMS)
    if query and ABOUT_YOU.search(text):
        out.append("slab")  # "who are you" / "are you on-chain", but not "can you explain fees"
    for w in WORD.findall(text.lower()):
        if query and w in SELF:
            out.append("slab")
            continue
        if w in STOP or len(w) < 2:
            continue
        out.append(_stem(w))
    return out


def _fact_passages(directory: Path = FACTS_DIR) -> list[Passage]:
    try:
        from packages.knowledge.qa import QA
    except ImportError:  # pragma: no cover
        QA = {}
    out = []
    for path in sorted(directory.glob("*.md")):
        source = "SLAB facts" if path.stem == "slab" else "SLAB Solana basics"
        for block in re.split(r"(?m)^## ", path.read_text(encoding="utf-8"))[1:]:
            title, _, body = block.partition("\n")
            if body.strip():
                keys = " ".join(q for qs, _ in QA.get(title.strip(), []) for q in qs)
                out.append(Passage(title.strip(), source, " ".join(body.split()), "facts", keys))
    return out


def _doc_passages(data_dir: Path) -> list[Passage]:
    out = []
    for name, label in DOC_SETS.items():
        path = data_dir / "processed" / name / "train.jsonl"
        if not path.exists():
            continue
        for line in path.open(encoding="utf-8"):
            text = json.loads(line).get("text", "")
            title, _, body = text.partition("\n")
            body = " ".join(body.split())
            for i in range(0, len(body), CHUNK_CHARS):
                chunk = body[i:i + CHUNK_CHARS]
                if len(chunk) > 120:
                    out.append(Passage(title.strip()[:80], label, chunk, "docs"))
    return out


class Index:
    def __init__(self, passages: list[Passage], k1: float = 1.4, b: float = 0.75):
        self.passages = passages
        self.k1, self.b = k1, b
        self.tf = [Counter(_words(" ".join((p.title, p.title, p.text, p.keys)))) for p in passages]
        self.titles = [set(_words(p.title)) for p in passages]
        self.len = [sum(t.values()) for t in self.tf]
        self.avg = sum(self.len) / max(1, len(self.len))
        df = Counter(w for t in self.tf for w in t)
        n = len(passages)
        self.idf = {w: math.log(1 + (n - d + 0.5) / (d + 0.5)) for w, d in df.items()}

    def search(self, query: str, k: int = 3) -> list[tuple[float, Passage]]:
        q = set(_words(query, query=True))
        scored = []
        for i, (tf, ln, p) in enumerate(zip(self.tf, self.len, self.passages)):
            s = 0.0
            for w in q:
                f = tf.get(w)
                if f:
                    s += self.idf[w] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * ln / self.avg))
            if s and q:
                s += 4.0 * len(q & self.titles[i]) / len(q)  # the question names this section
            if s:
                scored.append((s * (FACT_BOOST if p.kind == "facts" else 1.0), p))
        scored.sort(key=lambda x: -x[0])
        return scored[:k]


@lru_cache(maxsize=1)
def default_index() -> Index:
    return Index(_fact_passages() + _doc_passages(DATA_DIR))


# time words alone ("how are you today?") are small talk; they only mean live data next to a market word
_MARKET = r"(?:price|prices|worth|trading|volume|market ?cap|mcap|chart|pump\w*|dump\w*|news|tps|fees?|up|down)"
LIVE = re.compile(r"\b(?:live (?:price|chart|data)|price of|trading at|volume|news|pumping|dumping|"
                  rf"(?:today|right now|currently|tonight|this week|latest)\b.*\b{_MARKET}|"
                  rf"{_MARKET}\b.*\b(?:today|right now|currently|tonight|this week|latest))\b", re.I)
DOCS_MIN_SCORE = 14.0  # raw developer docs only when they match strongly; they confuse simple questions


CRYPTO = re.compile(r"\b(?:solana|sol|spl|tokens?|wallets?|nfts?|defi|crypto\w*|blockchains?|validators?|anchor|"
                    r"programs?|transactions?|seed phrase|airdrops?|rug\w*|swaps?|dex|stak\w+|lamports?|mint\w*|"
                    r"memecoins?|coins?|phantom|jupiter|raydium|pump\w*|slab|fees?|gas|on-?chain|keypair|"
                    r"private key|public key|address(?:es)?|holders?|liquidity|devnet|mainnet|smart contracts?|drainers?|scam\w*|phish\w*|seed|airdrop\w*|ape|degen|whales?|bonk)\b", re.I)


ADDRESS = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")


def about_slab(question: str) -> bool:
    """A question about SLAB itself (who/what/how big/can you...), with no address to look up."""
    if ADDRESS.search(question):
        return False
    # "do you know who Lincoln was?" / "can you tell me..." are about something else
    question = re.sub(r"^\W*(?:do|did) you (?:know|remember)\b|^\W*(?:can|could|would|will) you (?:tell|explain|show|give|help)\b(?: me)?|^\W*have you (?:heard|read)\b", "", question, flags=re.I)
    if not question.strip() or (re.match(r"\W*(?:who|what|when|where|why|how|about|of|if)\b(?!.*\b(?:you|slab))", question, re.I)):
        return False
    words = set(re.findall(r"[a-z]+", question.lower()))
    return bool(ABOUT_YOU.search(question) or CAN_DO.search(question) or SELF & words
                or re.search(r"\b(?:can|could|do) you (?:find|check|detect|spot|scan|see|track|look for)\b(?!.*\b(?:price|weather|news)\b)|\b(?:can|could|will|would) you (?:ever |eventually |someday |one day )?(?:become|grow|get|be)\b|\byour (?:future|plans?|goals?)\b|\b(?:use|made|built|created) you\b|\byou (?:alive|conscious|real|trade|learn)\b", question, re.I))


def self_answer(question: str) -> "Passage | None":
    """For questions about SLAB, the matching SLAB fact itself (the small model garbles these)."""
    if not about_slab(question):
        return None
    if CAN_DO.search(question):
        return lookup(question)
    if re.search(r"\b(?:use|talk to|ask) you\b|\bhow do you work\b", question, re.I):
        return next(p for p in default_index().passages if p.title == "How to use SLAB")
    for score, p in default_index().search(question, k=40):
        if p.source == "SLAB facts" and p.title != "Live prices, volume and news" and score >= 2.0:
            return p
    return None


CAN_DO = re.compile(r"\bwhat (?:all |else |things )?(?:can|could|do) you do\b|\bwhat are you (?:for|good at|able)\b|\bhow can you help\b", re.I)


def lookup(question: str, min_score: float = 4.0) -> Passage | None:
    """Best grounding passage for a question, or None when nothing matches well.

    Solana/crypto questions and questions about SLAB use SLAB's own facts and docs; everything
    else (history, science, people, places) looks up Simple English Wikipedia first.
    """
    if LIVE.search(question):
        return next(p for p in default_index().passages if p.title == "Live prices, volume and news")
    if CAN_DO.search(question):
        return next(p for p in default_index().passages if p.title == "What SLAB can and cannot do")
    if not CRYPTO.search(question) and not about_slab(question):
        from packages.knowledge import wiki
        hit = wiki.search(question)
        if hit:
            title, body, _ = hit
            return Passage(title=title, source=wiki.SOURCE, text=f"{title}\n{body}", kind="wiki")
    for score, passage in default_index().search(question, k=40):
        if score >= (DOCS_MIN_SCORE if passage.kind == "docs" else min_score):
            return passage
    return None


def grounded_prompt(question: str, passage: Passage | None) -> str:
    """Same layout the model saw in training (Dolly-style context after the question)."""
    if passage is None:
        return f"User: {question}\nSLAB:"
    return f"User: {question}\n\nContext: {passage.text}\nSLAB:"


LIVE_REPLY = ("I can't see live prices, trading volume or today's news, so I won't guess numbers. "
              "For today's figures, check a live site such as a block explorer, CoinGecko or DexScreener. "
              "I can still look up a specific token or wallet for you.")


_HI = "Hey! I'm SLAB. Ask me about Solana, paste a token to check, or ask about any topic or a sum."
SMALL_TALK_REPLIES = [(re.compile(p, re.I), r) for p, r in [
    (r"(?:yo+|sup|hey+|hi+|hello+|hiya|howdy|gm|gn|wa+s+u+p+|what'?s up|whats good|what'?s good)(?: slab)?\W*", _HI),
    (r"(?:thanks|thank you|thx|ty|tysm|appreciate it)(?: slab)?\W*", "You're welcome! Anything else?"),
    (r"(?:lol+|lmao+|haha+|hehe+|😂+)\W*", "Glad that got a laugh. Anything you want me to look up?"),
    (r"(?:ok+|okay|cool|nice|bet|word|k)\W*", "👍 Anything else you want to know?"),
    (r"(?:bye|cya|see ya|later|peace)\W*", "See you! Come back any time."),
]]


def direct_answer(question: str) -> str | None:
    """Questions the model must not answer from memory: live data (honest fixed reply) and plain
    arithmetic (exact calculator answer)."""
    from packages.knowledge.calc import calc
    worked = calc(question)
    if worked:
        return worked
    for pattern, reply in SMALL_TALK_REPLIES:
        if pattern.fullmatch(question.strip()):
            return reply
    if WEATHER.search(question):
        return WEATHER_REPLY
    return LIVE_REPLY if LIVE.search(question) else None


WEATHER = re.compile(r"\b(?:weather|forecast|raining|snowing|temperature (?:outside|today|in))\b", re.I)
WEATHER_REPLY = ("I can't see live weather. I don't have a window or a forecast feed, so I won't guess. "
                 "A weather app or website will have today's forecast.")
