import io
import tarfile

import pytest

from packages.datasets import solana_dev_guides, spl_token_docs


@pytest.mark.parametrize("module,paths", [
    (spl_token_docs, ["README.md", "program/README.md"]),
    (solana_dev_guides, ["skills/solana-dev/references/intro.md", "skills/solana-dev/references/tokens.md"]),
])
def test_pinned_prose_archives(tmp_path, monkeypatch, module, paths):
    monkeypatch.setattr(module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(module, "PROC_DIR", tmp_path / "processed" / module.__name__.split(".")[-1])
    manifests = []
    monkeypatch.setattr(module, "update_registry", manifests.append)
    archive = tmp_path / "source.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for path in paths + ["src/lib.rs"]:
            content = (f"# {path}\n\nThis guide explains how accounts and token balances work on Solana in {path}. " * 12).encode()
            if path.endswith(".rs"):
                content = b"fn main() {}"
            info = tarfile.TarInfo("repo/" + path)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    assert set(module.read_pages(archive)) == set(paths)
    manifest = module.process(archive, val_frac=0.5)
    assert manifest["license"] == module.LICENSE
    assert manifest["raw_documents"] == 2
    assert manifest["splits"]["train"]["examples"] >= 1
    assert manifest["splits"]["val"]["examples"] >= 1
    assert manifests == [manifest]
