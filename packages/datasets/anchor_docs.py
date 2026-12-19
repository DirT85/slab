"""Pinned Apache-2.0 Anchor documentation, prose only, held out by page."""
from __future__ import annotations

import json
import tarfile
import urllib.request
from pathlib import Path

from packages.common import DATA_DIR
from packages.datasets._developer_docs import build
from packages.datasets.tinystories import update_registry

NAME = "solana-foundation/anchor"
REVISION = "bcc23b3d53cddae86db1a5aebe1d4ff758199cfc"
SOURCE_URL = f"https://codeload.github.com/solana-foundation/anchor/tar.gz/{REVISION}"
LICENSE = "Apache-2.0"
RAW_PATH = DATA_DIR / "raw" / f"anchor-{REVISION[:12]}.tar.gz"
PROC_DIR = DATA_DIR / "processed" / "anchor_docs"
DOCS_ROOT = "docs-v2/src/content/docs/"


def download(dest: Path = RAW_PATH) -> Path:
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    with urllib.request.urlopen(SOURCE_URL, timeout=60) as response, tmp.open("wb") as out:
        while chunk := response.read(1024 * 1024):
            out.write(chunk)
    tmp.replace(dest)
    return dest


def read_pages(archive: Path) -> dict[str, str]:
    pages = {}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            rel = member.name.split("/", 1)[1] if "/" in member.name else member.name
            if rel.startswith(DOCS_ROOT) and rel.endswith((".md", ".mdx")):
                pages[rel] = tar.extractfile(member).read().decode("utf-8", "replace")
    return pages


def process(archive: Path, val_frac: float = 0.1, seed: int = 1337) -> dict:
    return build(archive, read_pages(archive), name=NAME, source_url=SOURCE_URL, revision=REVISION,
                 license_id=LICENSE, data_dir=DATA_DIR, proc_dir=PROC_DIR,
                 purpose="Solana developer knowledge: Anchor framework documentation",
                 provenance_note="Human-written Anchor framework docs at the pinned repository commit.",
                 registry_update=update_registry, val_frac=val_frac, seed=seed)


def iter_texts(split: str):
    with (PROC_DIR / f"{split}.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            yield json.loads(line)["text"]


if __name__ == "__main__":
    result = process(download())
    print(json.dumps({k: result[k] for k in ("raw_documents", "usable_pages", "kept_documents", "rejected", "splits")}, indent=2))
