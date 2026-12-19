"""Serving-compatible chat examples and answer spans for SFT."""
from __future__ import annotations

import re
import unicodedata

ROLE_LINE = re.compile(r'(?m)^(?:User|SLAB):')


def clean(value: str) -> str:
    text = unicodedata.normalize('NFKC', value or '').replace('\r\n', '\n')
    text = re.sub(r'[\t ]+', ' ', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def format_turns(turns: list[tuple[str, str]]) -> str:
    """One or more User/SLAB turns, including the answer stop newline."""
    if not turns:
        raise ValueError('empty conversation')
    out = []
    for question, answer in turns:
        question, answer = clean(question), clean(answer)
        if not question or not answer or ROLE_LINE.search(question) or ROLE_LINE.search(answer):
            raise ValueError('empty turn or embedded role delimiter')
        out.append(f'User: {question}\nSLAB: {answer}\n')
    return ''.join(out)


def answer_spans(text: str) -> list[tuple[int, int]]:
    """Character spans for answer text plus its trailing newline in canonical chat."""
    spans = []
    cursor = 0
    while cursor < len(text):
        if not text.startswith('User: ', cursor):
            raise ValueError('invalid chat User prefix')
        marker = text.find('\nSLAB: ', cursor)
        if marker < 0:
            raise ValueError('missing SLAB prefix')
        start = marker + len('\nSLAB: ')
        next_user = text.find('\nUser: ', start)
        end = next_user + 1 if next_user >= 0 else len(text)
        if end <= start or text[end - 1] != '\n':
            raise ValueError('missing answer or stop newline')
        spans.append((start, end))
        cursor = end
    return spans
