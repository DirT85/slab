"""SLAB's own practice chats: hand-written Q&A grounded in packages/knowledge/facts (as SLAB, with context)."""
from __future__ import annotations

import json

from packages.common import DATA_DIR
from packages.datasets.chat_format import format_turns
from packages.knowledge.qa import QA
from packages.knowledge.retrieve import _fact_passages

PROC_DIR = DATA_DIR / 'processed' / 'chat_slab'


def build() -> dict[str, list[str]]:
    """Every question with its section as Context; SLAB-facts questions also without context.

    The last phrasing of each group with 3+ phrasings is held out for validation.
    """
    sections = {p.title: p for p in _fact_passages()}
    splits = {'train': [], 'val': []}
    for title, groups in QA.items():
        passage = sections[title]
        for questions, answer in groups:
            for i, q in enumerate(questions):
                split = 'val' if len(questions) >= 3 and i == len(questions) - 1 else 'train'
                splits[split].append(format_turns([(f'{q}\n\nContext: {passage.text}', answer)]))
                if passage.source == 'SLAB facts':
                    splits[split].append(format_turns([(q, answer)]))
    return splits


def process() -> dict:
    splits = build()
    PROC_DIR.mkdir(parents=True, exist_ok=True)
    for split, docs in splits.items():
        with (PROC_DIR / f'{split}.jsonl').open('w', encoding='utf-8') as out:
            for text in docs:
                out.write(json.dumps({'text': text}, ensure_ascii=False) + '\n')
    return {k: len(v) for k, v in splits.items()}


def iter_texts(split: str):
    path = PROC_DIR / f'{split}.jsonl'
    if not path.exists():
        process()
    with path.open(encoding='utf-8') as source:
        for line in source:
            yield json.loads(line)['text']


if __name__ == '__main__':
    print(process())
