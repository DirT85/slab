"""Practice Q&A written FROM real Solana/Anchor docs by a local helper model (LM Studio), as SLAB chats.

Each doc passage gets up to 3 question/answer pairs that must be answerable from that passage
alone. Pairs are kept only if every number in the answer appears in the passage, the answer is
short, and it is not a duplicate. The passage is kept as Context, the same way chat answers are
grounded at run time ("look it up first").

  python -m packages.datasets.chat_docs_qa generate --until 08:00   # resumable, appends
  python -m packages.datasets.chat_docs_qa process                  # raw -> train/val
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import time
import urllib.request

from packages.common import DATA_DIR
from packages.datasets.chat_format import format_turns

PROC_DIR = DATA_DIR / 'processed' / 'chat_docs_qa'
RAW = PROC_DIR / 'raw.jsonl'
SOURCES = ('solana_docs', 'anchor_docs', 'solana_dev_guides', 'spl_token_docs')
API = 'http://localhost:1234/v1/chat/completions'
MODEL = 'qwen3.5-9b-coder'
WORKERS = 4  # LM Studio serves parallel requests; ~2-3x the passages per hour on one GPU
NUM = re.compile(r'\d[\d,.]*')

WIKI = DATA_DIR / 'raw' / 'simplewiki' / 'simple-20231101-b04c8d1c.parquet'  # CC BY-SA 3.0, wikimedia/wikipedia
WIKI_MAX = 60_000  # longest (most notable) articles first; one lead passage each
KIND = {'simplewiki': 'Simple English Wikipedia (CC BY-SA)'}

PROMPT = """Below is a passage from {kind}.
Write {n} question-and-answer pairs that a curious beginner might ask, where the answer is fully
contained in the passage. Answers: 1-3 short sentences, plain English, friendly, no markdown,
no code blocks, no facts that are not in the passage. Each question must make sense on its own
(name the subject, never "this passage" or "he"). Skip the passage (return []) if it is
mostly code, a list, a table of contents, or legal text.
Return ONLY a JSON list like [{{"q": "...", "a": "..."}}].

PASSAGE:
{passage}"""


def passages(max_chars: int = 1100):
    """(source, passage) chunks of whole paragraphs from the processed doc datasets."""
    for src in SOURCES:
        for split in ('train', 'val'):
            path = DATA_DIR / 'processed' / src / f'{split}.jsonl'
            if not path.exists():
                continue
            for line in path.open(encoding='utf-8'):
                text = json.loads(line)['text']
                buf = ''
                for para in re.split(r'\n{1,}', text):
                    para = para.strip()
                    if not para:
                        continue
                    if buf and len(buf) + len(para) > max_chars:
                        if len(buf) > 300:
                            yield src, buf
                        buf = ''
                    buf = f'{buf}\n{para}' if buf else para[:max_chars]
                if len(buf) > 300:
                    yield src, buf
    if WIKI.exists():
        import pyarrow.parquet as pq
        t = pq.read_table(WIKI, columns=['title', 'text'])
        rows = sorted(zip(t['title'].to_pylist(), t['text'].to_pylist()), key=lambda r: -len(r[1]))
        rows = [r for r in rows if not re.match(r'(Lists? of|Timeline of|Glossary of|Index of|Deaths in|Meanings of|[0-9]+( BC)?$|[0-9]{4} in )', r[0])]
        for title, text in rows[:WIKI_MAX]:
            lead = ''
            for para in text.split('\n'):
                para = para.strip()
                if not para:
                    continue
                if lead and len(lead) + len(para) > max_chars:
                    break
                lead = f'{lead}\n{para}' if lead else para[:max_chars]
            if len(lead) > 300:
                yield 'simplewiki', f'{title}\n{lead}'


def _key(passage: str) -> str:
    return hashlib.sha1(passage.encode()).hexdigest()[:16]


def keep(q: str, a: str, passage: str) -> bool:
    if not (8 <= len(q) <= 160 and 15 <= len(a) <= 400):
        return False
    if '```' in a or a.count('\n') > 2:
        return False
    nums = set(NUM.findall(passage.replace(',', '')))
    return all(n.rstrip('.') in nums or n.rstrip('.') in passage for n in NUM.findall(a.replace(',', '')))


def ask(passage: str, n: int = 3, timeout: int = 180, kind: str = 'Solana developer documentation') -> list[dict]:
    # thinking off: it spent the whole token budget "reasoning" and returned nothing
    body = json.dumps({'model': MODEL, 'temperature': 0.4, 'max_tokens': 700,
                       'chat_template_kwargs': {'enable_thinking': False}, 'reasoning_effort': 'none',
                       'messages': [{'role': 'system', 'content': '/no_think'},
                                    {'role': 'user', 'content': PROMPT.format(n=n, passage=passage, kind=kind)}]}).encode()
    req = urllib.request.Request(API, body, {'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        text = json.load(r)['choices'][0]['message']['content']
    text = re.sub(r'<think>.*?</think>', '', text, flags=re.S)
    m = re.search(r'\[.*\]', text, re.S)
    if not m:
        return []
    try:
        items = json.loads(m.group(0))
    except ValueError:
        return []
    return [i for i in items if isinstance(i, dict) and isinstance(i.get('q'), str) and isinstance(i.get('a'), str)]


def generate(until: dt.datetime, log=print) -> dict:
    PROC_DIR.mkdir(parents=True, exist_ok=True)
    done, seen_q = set(), set()
    if RAW.exists():
        for line in RAW.open(encoding='utf-8'):
            row = json.loads(line)
            done.add(row['key'])
            seen_q.update(p['q'].lower() for p in row['pairs'])
    stats = {'passages': 0, 'kept': 0, 'dropped': 0, 'errors': 0}
    t0 = time.time()
    from concurrent.futures import ThreadPoolExecutor

    def todo():
        for src, passage in passages():
            key = _key(passage)
            if key not in done:
                done.add(key)
                yield src, passage, key

    def work(item):
        src, passage, key = item
        try:
            return item, ask(passage, kind=KIND.get(src, 'Solana developer documentation')), None
        except Exception as e:  # noqa: BLE001 - keep going overnight; count and log
            return item, [], e

    it = todo()
    with RAW.open('a', encoding='utf-8') as out, ThreadPoolExecutor(WORKERS) as pool:
        while dt.datetime.now() < until:
            batch = [x for _, x in zip(range(WORKERS * 2), it)]
            if not batch:
                break
            for (src, passage, key), items, err in pool.map(work, batch):
                if err is not None:
                    stats['errors'] += 1
                    log(f'error: {err}')
                    continue
                pairs = []
                for item in items[:3]:
                    q, a = item['q'].strip(), item['a'].strip()
                    if q.lower() in seen_q or not keep(q, a, passage):
                        stats['dropped'] += 1
                        continue
                    seen_q.add(q.lower())
                    pairs.append({'q': q, 'a': a})
                out.write(json.dumps({'key': key, 'source': src, 'passage': passage, 'pairs': pairs}, ensure_ascii=False) + '\n')
                out.flush()
                stats['passages'] += 1
                stats['kept'] += len(pairs)
                if stats['passages'] % 50 == 0:
                    rate = stats['passages'] / max(1, time.time() - t0) * 3600
                    log(f"{stats} · {rate:.0f} passages/h")
        else:
            log('deadline reached')
    log(f'finished {stats}')
    return stats


def process() -> dict:
    """raw.jsonl -> train/val (every 20th passage's pairs held out) in the grounded chat format."""
    splits = {'train': [], 'val': []}
    for i, line in enumerate(RAW.open(encoding='utf-8')):
        row = json.loads(line)
        split = 'val' if i % 20 == 19 else 'train'
        for p in row['pairs']:
            try:
                splits[split].append(format_turns([(f"{p['q']}\n\nContext: {row['passage']}", p['a'])]))
            except ValueError:
                continue
    for split, docs in splits.items():
        with (PROC_DIR / f'{split}.jsonl').open('w', encoding='utf-8') as out:
            for text in docs:
                out.write(json.dumps({'text': text}, ensure_ascii=False) + '\n')
    return {k: len(v) for k, v in splits.items()}


def iter_texts(split: str):
    path = PROC_DIR / f'{split}.jsonl'
    if not path.exists():
        return
    for line in path.open(encoding='utf-8'):
        yield json.loads(line)['text']


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['generate', 'process', 'count'])
    ap.add_argument('--until', default='08:00', help='local HH:MM to stop (next occurrence)')
    a = ap.parse_args()
    if a.cmd == 'generate':
        now = dt.datetime.now()
        h, m = map(int, a.until.split(':'))
        until = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if until <= now:
            until += dt.timedelta(days=1)
        generate(until, log=lambda s: print(time.strftime('%H:%M:%S'), s, flush=True))
    elif a.cmd == 'process':
        print(process())
    else:
        print(sum(1 for _ in passages()), 'passages')
