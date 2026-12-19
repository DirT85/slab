"""FineWeb-Edu (ODC-By 1.0) -> SLAB web tokenizer + uint16 token files for large-scale pretraining.

Meant to run on a rented GPU box (RunPod) where disk and bandwidth are plentiful; a tiny trial
(`--files 1 --max-docs 20000`) runs on the owner's desktop.

Steps (each resumable; finished outputs are reused):
  1. download   pinned parquet shards of sample/10BT (size-checked, .part files resumed)
  2. tokenizer  train a 32k byte-level BPE on the first N documents (SLAB's own tokenizer)
  3. tokenize   all documents -> train.bin / val.bin (uint16, EOS between documents)
  4. manifest   license, revision, shard sizes, token counts, tokenizer sha -> manifest.json

Usage: python -m packages.datasets.fineweb_edu --out /workspace/fineweb --files 7
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
import urllib.request
from pathlib import Path

import numpy as np

NAME = "HuggingFaceFW/fineweb-edu"
CONFIG = "sample/10BT"
REVISION = "87f09149ef4734204d70ed1d046ddc9ca3f2b8f9"
LICENSE = "ODC-By-1.0"
N_SHARDS = 14
VOCAB = 32768
SPECIAL = ["<|pad|>", "<|bos|>", "<|eos|>", "<|unk|>"]
EOS_ID = 2


def shard_name(i: int) -> str:
    return f"{i:03d}_00000.parquet"


def shard_url(i: int) -> str:
    return f"https://huggingface.co/datasets/{NAME}/resolve/{REVISION}/{CONFIG}/{shard_name(i)}"


def expected_sizes() -> dict[str, int]:
    url = f"https://huggingface.co/api/datasets/{NAME}/tree/{REVISION}/{CONFIG}"
    with urllib.request.urlopen(url, timeout=60) as r:
        return {Path(x["path"]).name: x["size"] for x in json.load(r)}


def download(out: Path, n: int, log=print, start: int = 0) -> list[Path]:
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    sizes = expected_sizes()
    paths = []
    for i in range(start, start + n):
        name = shard_name(i)
        dest = raw / name
        want = sizes[name]
        if dest.exists() and dest.stat().st_size == want:
            paths.append(dest)
            continue
        part = dest.with_suffix(".part")
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(shard_url(i), headers={"Range": f"bytes={have}-"} if have else {})
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=120) as r, open(part, "ab" if have else "wb") as f:
            while chunk := r.read(8 << 20):
                f.write(chunk)
        if part.stat().st_size != want:
            raise IOError(f"{name}: got {part.stat().st_size} bytes, expected {want}")
        part.rename(dest)
        log(f"downloaded {name} ({want / 1e9:.2f} GB, {time.time() - t0:.0f}s)")
        paths.append(dest)
    return paths


def iter_docs(paths: list[Path], max_docs: int | None = None, skip: int = 0):
    """Yield document texts in a fixed order across shards."""
    import pyarrow.parquet as pq
    seen = 0
    for p in paths:
        pf = pq.ParquetFile(p)
        for rg in range(pf.num_row_groups):
            for text in pf.read_row_group(rg, columns=["text"]).column("text").to_pylist():
                if seen < skip:
                    seen += 1
                    continue
                yield text
                seen += 1
                if max_docs is not None and seen - skip >= max_docs:
                    return


def train_tokenizer(paths: list[Path], out: Path, docs: int, vocab: int = VOCAB, log=print) -> Path:
    from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers
    path = out / f"slab-bpe-{vocab // 1024}k-web.json"
    if path.exists():
        return path
    t0 = time.time()
    tok = Tokenizer(models.BPE(unk_token="<|unk|>"))
    tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tok.decoder = decoders.ByteLevel()
    trainer = trainers.BpeTrainer(vocab_size=vocab, special_tokens=SPECIAL,
                                  initial_alphabet=pre_tokenizers.ByteLevel.alphabet(),
                                  min_frequency=2, show_progress=False)
    tok.train_from_iterator(iter_docs(paths, max_docs=docs), trainer=trainer)
    tmp = path.with_suffix(".tmp")
    tok.save(str(tmp))
    tmp.rename(path)
    log(f"tokenizer: vocab {tok.get_vocab_size()} from {docs} docs in {time.time() - t0:.0f}s")
    return path


def _write_tokens(tok, docs, dest: Path, batch: int = 2048, log=print, label: str = "") -> tuple[int, int, int]:
    """Encode docs in parallel batches; append uint16 ids + EOS to dest. Returns (docs, tokens, chars)."""
    n_docs = n_tok = n_chars = 0
    tmp = dest.with_suffix(".tmp")
    t0 = last = time.time()
    with open(tmp, "wb") as f:
        buf: list[str] = []

        def flush():
            nonlocal n_docs, n_tok, n_chars
            enc = tok.encode_batch(buf)
            parts = []
            for e in enc:
                parts.append(np.asarray(e.ids, dtype=np.uint16))
                parts.append(np.asarray([EOS_ID], dtype=np.uint16))
            arr = np.concatenate(parts)
            arr.tofile(f)
            n_docs += len(buf)
            n_tok += len(arr)
            n_chars += sum(len(t) for t in buf)
            buf.clear()

        for text in docs:
            buf.append(text)
            if len(buf) >= batch:
                flush()
                if time.time() - last > 60:
                    last = time.time()
                    log(f"{label} {n_tok / 1e9:.2f}B tokens, {n_tok / (last - t0) / 1e6:.1f}M tok/s")
        if buf:
            flush()
    tmp.rename(dest)
    return n_docs, n_tok, n_chars


def prepare(out: Path, files: int = 7, tok_docs: int = 300_000, val_docs: int = 10_000,
            max_docs: int | None = None, log=print, start: int = 0) -> dict:
    from tokenizers import Tokenizer
    out.mkdir(parents=True, exist_ok=True)
    if max_docs is not None and max_docs <= val_docs:
        raise ValueError("max_docs must exceed val_docs")
    paths = download(out, files, log, start=start) if start else download(out, files, log)
    # start>0 (more reading): val = first val_docs of the FIRST shard used (with start=6 that is the
    # same held-out val as the original 7-shard build); train = the rest of it + the later shards
    vpaths, tpaths = (paths[:1], paths[1:]) if start else (paths[-1:], paths[:-1])
    tok_path = train_tokenizer(paths, out, docs=min(tok_docs, max_docs or tok_docs), log=log)
    tok = Tokenizer.from_file(str(tok_path))
    # val = the first val_docs documents of the LAST shard used; train = everything else
    train_bin, val_bin = out / "train.bin", out / "val.bin"
    stats = {}
    if not val_bin.exists():
        stats["val"] = _write_tokens(tok, iter_docs(vpaths, max_docs=val_docs), val_bin, log=log, label="val")
    if not train_bin.exists():
        def train_docs():
            yield from iter_docs(vpaths, skip=val_docs)
            yield from iter_docs(tpaths)
        src = train_docs()
        if max_docs is not None:  # trial: cap the total document count
            import itertools
            src = itertools.islice(src, max_docs - val_docs)
        stats["train"] = _write_tokens(tok, src, train_bin, log=log, label="train")
    man_path = out / "manifest.json"
    old = json.loads(man_path.read_text()) if man_path.exists() else {}
    splits = old.get("splits", {})
    for k, (d, t, c) in stats.items():
        splits[k] = {"docs": d, "tokens": t, "chars": c, "chars_per_token": c / max(1, t - d)}
    manifest = {
        "name": NAME, "config": CONFIG, "revision": REVISION, "license": LICENSE,
        "attribution": "FineWeb-Edu by Hugging Face (ODC-By 1.0); built from Common Crawl.",
        "shards": [{"name": p.name, "bytes": p.stat().st_size} for p in paths],
        "tokenizer": {"path": tok_path.name, "vocab_size": tok.get_vocab_size(),
                      "sha256": hashlib.sha256(tok_path.read_bytes()).hexdigest(),
                      "trained_on_docs": min(tok_docs, max_docs or tok_docs)},
        "splits": splits, "dtype": "uint16", "eos_id": EOS_ID,
        "val_rule": f"first {val_docs} docs of {vpaths[0].name}; never in train",
        "built_at": time.time(),
    }
    man_path.write_text(json.dumps(manifest, indent=2))
    return manifest


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path(os.environ.get("SLAB_WEB_DATA", "/workspace/fineweb")))
    ap.add_argument("--files", type=int, default=7, help=f"parquet shards to use (1-{N_SHARDS}, ~0.7B tokens each)")
    ap.add_argument("--tok-docs", type=int, default=300_000)
    ap.add_argument("--val-docs", type=int, default=10_000)
    ap.add_argument("--start", type=int, default=0, help="first shard index (0 = original build)")
    ap.add_argument("--max-docs", type=int, default=None, help="trial: cap total documents")
    a = ap.parse_args()
    m = prepare(a.out, a.files, a.tok_docs, a.val_docs, a.max_docs, start=a.start)
    print(json.dumps({k: m[k] for k in ("tokenizer", "splits")}, indent=2))
