"""Pinned Databricks Dolly instruction data in serving-compatible chat format."""
from __future__ import annotations

import hashlib
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from packages.common import DATA_DIR, sha256_file
from packages.datasets.chat_format import clean, format_turns
from packages.datasets.tinystories import EMAIL_RE, PHONE_RE, update_registry

NAME = 'databricks/databricks-dolly-15k'
REVISION = 'bdd27f4d94b9c1f951818a7da7fd7aeea5dbff1a'
LICENSE = 'CC BY-SA 3.0'
SOURCE_URL = f'https://huggingface.co/datasets/{NAME}/resolve/{REVISION}/databricks-dolly-15k.jsonl'
RAW_PATH = DATA_DIR / 'raw' / f'dolly-{REVISION[:12]}.jsonl'
PROC_DIR = DATA_DIR / 'processed' / 'chat_dolly'


def download(dest: Path = RAW_PATH) -> Path:
    if dest.exists() and dest.stat().st_size:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix('.part')
    with urllib.request.urlopen(SOURCE_URL, timeout=120) as response, tmp.open('wb') as output:
        while chunk := response.read(1 << 20):
            output.write(chunk)
    tmp.replace(dest)
    return dest


def example(row: dict) -> str:
    question = clean(row.get('instruction', ''))
    context = clean(row.get('context', ''))
    answer = clean(row.get('response', ''))
    if context:
        question += f'\n\nContext: {context}'
    if not 8 <= len(question) <= 12000 or not 2 <= len(answer) <= 16000:
        raise ValueError('length')
    if EMAIL_RE.search(question + answer) or PHONE_RE.search(question + answer):
        raise ValueError('possible_pii')
    return format_turns([(question, answer)])


def process(archive: Path, *, val_frac=0.1, seed=1337) -> dict:
    if not 0 < val_frac < 1:
        raise ValueError('invalid validation fraction')
    splits = {'train': [], 'val': []}
    rejected = {}
    seen = set()
    raw_rows = 0
    with Path(archive).open(encoding='utf-8') as source:
        for line in source:
            raw_rows += 1
            try:
                text = example(json.loads(line))
            except (ValueError, KeyError) as exc:
                key = str(exc) or 'invalid_row'
                rejected[key] = rejected.get(key, 0) + 1
                continue
            sha = hashlib.sha256(text.casefold().encode()).hexdigest()
            if sha in seen:
                rejected['duplicate'] = rejected.get('duplicate', 0) + 1
                continue
            seen.add(sha)
            bucket = int(hashlib.sha256(f'{seed}:{sha}'.encode()).hexdigest()[:16], 16) / 2**64
            splits['val' if bucket < val_frac else 'train'].append(text)
    if not splits['train'] or not splits['val']:
        raise ValueError('empty train or validation split')
    PROC_DIR.mkdir(parents=True, exist_ok=True)
    outputs = {}
    for split, docs in splits.items():
        path = PROC_DIR / f'{split}.jsonl'
        with path.open('w', encoding='utf-8') as output:
            for text in docs:
                output.write(json.dumps({'text': text}, ensure_ascii=False) + '\n')
        outputs[split] = {'path': str(path.relative_to(DATA_DIR)), 'examples': len(docs),
                          'chars': sum(map(len, docs)), 'sha256': sha256_file(path)}
    manifest = {'name': NAME, 'source_url': SOURCE_URL, 'revision': REVISION, 'license': LICENSE,
                'license_verified_via': 'Hugging Face dataset card and API at pinned revision',
                'download_date': datetime.now(timezone.utc).isoformat(),
                'raw_sha256': sha256_file(archive), 'raw_bytes': Path(archive).stat().st_size,
                'raw_documents': raw_rows, 'kept_documents': sum(len(v) for v in splits.values()),
                'rejected': rejected, 'splits': outputs, 'split_seed': seed,
                'processing': ['NFKC/whitespace normalization', 'PII and role-delimiter filtering',
                               'exact text dedupe', 'hash-based train/validation split',
                               'User/SLAB format with answer stop newline'],
                'purpose': 'SLAB chat answer-only SFT',
                'provenance_note': 'Human-written Databricks employee instruction and answer records.',
                'redistribution': 'Raw data not redistributed. CC BY-SA 3.0 attribution and ShareAlike apply to redistributed adapted data; preserve the license and source attribution.',
                'tokens': None}
    update_registry(manifest)
    return manifest


def iter_texts(split: str):
    with (PROC_DIR / f'{split}.jsonl').open(encoding='utf-8') as source:
        for line in source:
            yield json.loads(line)['text']


if __name__ == '__main__':
    result = process(download())
    print(json.dumps({k: result[k] for k in ('raw_documents', 'kept_documents', 'rejected', 'splits')}, indent=2))
