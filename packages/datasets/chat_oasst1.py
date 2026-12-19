"""Pinned reviewed OASST1 trees, ranked and deduped against OASST2."""
from __future__ import annotations

import gzip
import hashlib
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from packages.common import DATA_DIR, sha256_file
from packages.datasets.chat_format import answer_spans
from packages.datasets.chat_oasst import conversation
from packages.datasets.tinystories import update_registry

NAME = 'OpenAssistant/oasst1'
REVISION = 'fdf72ae0827c1cda404aff25b6603abec9e3399b'
LICENSE = 'Apache-2.0'
FILE = '2023-04-12_oasst_all.trees.jsonl.gz'
SOURCE_URL = f'https://huggingface.co/datasets/{NAME}/resolve/{REVISION}/{FILE}'
RAW_PATH = DATA_DIR / 'raw' / f'oasst1-all-{REVISION[:12]}.trees.jsonl.gz'
PROC_DIR = DATA_DIR / 'processed' / 'chat_oasst1'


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


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.strip().casefold().encode()).hexdigest()


def _oasst2_fingerprints(path: Path):
    seen = set()
    for split in ('train', 'val'):
        source = path / f'{split}.jsonl'
        if not source.exists():
            continue
        with source.open(encoding='utf-8') as stream:
            for line in stream:
                seen.add(_fingerprint(json.loads(line)['text']))
    return seen


def process(archive: Path, *, oasst2_dir: Path | None = None, val_frac=0.1, seed=1337) -> dict:
    if not 0 < val_frac < 1:
        raise ValueError('invalid validation fraction')
    if oasst2_dir is None:
        oasst2_dir = DATA_DIR / 'processed' / 'chat_oasst'
    oasst2 = _oasst2_fingerprints(Path(oasst2_dir))
    if not oasst2:
        raise ValueError('OASST2 processed split required for cross-dedupe')
    splits = {'train': [], 'val': []}
    rejected = {}
    seen_ids, seen_text = set(), set()
    raw_trees = 0
    with gzip.open(archive, 'rt', encoding='utf-8') as source:
        for line in source:
            raw_trees += 1
            tree = json.loads(line)
            tree_id = tree.get('message_tree_id')
            if not tree_id or tree_id in seen_ids:
                rejected['duplicate_or_missing_tree_id'] = rejected.get('duplicate_or_missing_tree_id', 0) + 1
                continue
            seen_ids.add(tree_id)
            text = conversation(tree, rejected)
            if not text:
                rejected['no_reviewed_conversation'] = rejected.get('no_reviewed_conversation', 0) + 1
                continue
            text = text.rstrip('\n') + '\n'
            try:
                answer_spans(text)
            except ValueError:
                rejected['invalid_chat_format'] = rejected.get('invalid_chat_format', 0) + 1
                continue
            sha = _fingerprint(text)
            if sha in oasst2 or sha in seen_text:
                rejected['duplicate_oasst2_or_local'] = rejected.get('duplicate_oasst2_or_local', 0) + 1
                continue
            seen_text.add(sha)
            bucket = int(hashlib.sha256(f'{seed}:{tree_id}'.encode()).hexdigest()[:16], 16) / 2**64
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
                'raw_documents': raw_trees, 'kept_documents': sum(len(v) for v in splits.values()),
                'rejected': rejected, 'splits': outputs, 'split_seed': seed,
                'processing': ['English reviewed accepted nondeleted nonsynthetic turns',
                               'highest-ranked eligible reply path per tree',
                               'exact conversation dedupe against OASST2 and OASST1',
                               'tree-ID train/validation split', 'User/SLAB format with answer stop newline'],
                'purpose': 'SLAB chat answer-only SFT',
                'provenance_note': 'OpenAssistant human-written and human-reviewed OASST1 conversation trees.',
                'redistribution': 'Raw data not redistributed; Apache-2.0 attribution: OpenAssistant.',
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
