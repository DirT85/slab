"""Pinned developer corpora: in-memory archives only, no network or source code."""
import io
import json
import tarfile

import pytest

from packages.datasets import anchor_docs, program_examples


def archive(tmp_path, module, n=12):
    path = tmp_path / "docs.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        for i in range(n):
            rel = (f"docs-v2/src/content/docs/v2/page{i}.mdx" if module is anchor_docs
                   else f"basics/example{i}/README.md")
            text = f"""---
title: Example {i}
---
import Hidden from './code'

## Account setup

An example {i} describes how a Solana program validates an account before
changing its state. The explanation covers signers, ownership and rent, so a
developer can reason about the transaction rather than copy a snippet.

```rust
secret_code_{i}();
```

The account rules matter because a program must check each input before
writing data. This page explains the constraint and the expected behavior
when an invalid account is passed to the program.
""".encode()
            member = tarfile.TarInfo(f"repo-{module.REVISION}/{rel}")
            member.size = len(text)
            tar.addfile(member, io.BytesIO(text))
        extra = ("README.md" if module is anchor_docs else "basics/example0/src/lib.rs")
        body = b"ignored source"
        member = tarfile.TarInfo(f"repo-{module.REVISION}/{extra}")
        member.size = len(body)
        tar.addfile(member, io.BytesIO(body))
    return path


@pytest.mark.parametrize("module,license_id", [(anchor_docs, "Apache-2.0"), (program_examples, "MIT")])
def test_prose_only_registry_and_page_holdout(tmp_path, monkeypatch, module, license_id):
    monkeypatch.setattr(module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(module, "PROC_DIR", tmp_path / "processed" / module.__name__.split(".")[-1])
    records = []
    monkeypatch.setattr(module, "update_registry", records.append)
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network used")))
    manifest = module.process(archive(tmp_path, module))
    assert manifest["license"] == license_id and manifest["revision"] == module.REVISION
    assert manifest["raw_documents"] == 12 and manifest["kept_documents"] >= 10
    assert records == [manifest]
    train = list(module.iter_texts("train"))
    val = list(module.iter_texts("val"))
    assert train and val
    assert not ({d.split("\n")[0] for d in train} & {d.split("\n")[0] for d in val})
    assert all("secret_code" not in d and "import Hidden" not in d for d in train + val)
    assert all("account rules matter" in d.lower() for d in train + val)
