"""Solana docs corpus: cleaning + by-page split, from a tiny in-memory archive (no network)."""
import io
import json
import tarfile

from packages.datasets import solana_docs as sd

PAGE = """---
title: What is a Validator?
---
import Foo from '@site/x'

A validator is a computer that runs the Solana software and helps
confirm transactions. See [the docs](https://example.com/x) for more.

```bash
solana-validator --help
```

## Voting

Validators vote on blocks <em>they</em> consider valid, and earn rewards for
participating in consensus over many slots and epochs on the cluster.
"""


def _archive(tmp_path, n=12):
    p = tmp_path / "a.tar.gz"
    with tarfile.open(p, "w:gz") as tar:
        for i in range(n):
            data = PAGE.replace("Validator?", f"Validator {i}?").encode()
            info = tarfile.TarInfo(f"docs-abc/src/page{i}.md")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        info = tarfile.TarInfo("docs-abc/README.md")
        info.size = 5
        tar.addfile(info, io.BytesIO(b"hello"))
    return p


def test_clean_strips_markup_and_reflows(tmp_path, monkeypatch):
    monkeypatch.setattr(sd, "DATA_DIR", tmp_path)
    monkeypatch.setattr(sd, "PROC_DIR", tmp_path / "out")
    monkeypatch.setattr(sd, "update_registry", lambda m: None)
    m = sd.process(_archive(tmp_path))
    rows = [json.loads(l)["text"] for l in open(tmp_path / "out" / "train.jsonl")]
    t = rows[0]
    assert t.startswith("What is a Validator")
    assert "helps confirm transactions" in t  # hard wrap joined
    assert "the docs for more" in t  # link text kept, URL dropped
    assert "http" not in t and "import" not in t and "solana-validator" not in t and "<em>" not in t
    assert m["raw_documents"] == 12  # README outside src/ ignored
    assert m["license"] == "Apache-2.0" and m["revision"] == sd.REVISION


def test_val_split_holds_out_whole_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(sd, "DATA_DIR", tmp_path)
    monkeypatch.setattr(sd, "PROC_DIR", tmp_path / "out")
    monkeypatch.setattr(sd, "update_registry", lambda m: None)
    m = sd.process(_archive(tmp_path, n=20))
    tr = {json.loads(l)["text"].split("\n")[0] for l in open(tmp_path / "out" / "train.jsonl")}
    va = {json.loads(l)["text"].split("\n")[0] for l in open(tmp_path / "out" / "val.jsonl")}
    assert va and not (tr & va)
    assert m["splits"]["val"]["examples"] == 2
