"""Cut a small model's answer where it starts repeating itself (sentences, list items, lines)."""
from __future__ import annotations

import re

_SPLIT = re.compile(r'(?<=[.!?])\s+|\n+|\s+-\s+(?=[A-Z])')


def _norm(s: str) -> str:
    return re.sub(r'[^a-z0-9]+', ' ', s.lower()).strip()


def trim_repeats(text: str) -> str:
    """Keep text up to the first sentence/line that repeats an earlier one (or its first 6 words)."""
    text = text.strip()
    seen, heads = set(), set()
    pos = 0
    for m in re.finditer(_SPLIT.pattern + r'|$', text):
        piece = text[pos:m.start()]
        n = _norm(piece)
        head = ' '.join(n.split()[:6])
        long = len(n.split()) >= 6
        if n and (n in seen or (long and (head in heads or any(n in p or p in n for p in seen if len(p.split()) >= 6)))):
            return text[:pos].rstrip(' -\n') or text
        if n:
            seen.add(n)
            heads.add(head)
        pos = m.end()
        if m.start() == len(text):
            break
    return text
