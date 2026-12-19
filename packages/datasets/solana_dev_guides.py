"""Pinned MIT Solana Dev Skill reference prose."""
from __future__ import annotations

import json
import tarfile
import urllib.request
from pathlib import Path

from packages.common import DATA_DIR
from packages.datasets._developer_docs import build
from packages.datasets.tinystories import update_registry

NAME = "solana-foundation/solana-dev-skill"
REVISION = "a21c280e4e4175a496169fd8c63660da1ccf724d"
LICENSE = "MIT"
SOURCE_URL = f"https://codeload.github.com/{NAME}/tar.gz/{REVISION}"
RAW_PATH = DATA_DIR / "raw" / f"solana-dev-skill-{REVISION[:12]}.tar.gz"
PROC_DIR = DATA_DIR / "processed" / "solana_dev_guides"
DOCS_ROOT = "skills/solana-dev/references/"


def download(dest: Path = RAW_PATH) -> Path:
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    with urllib.request.urlopen(SOURCE_URL, timeout=120) as response, tmp.open("wb") as output:
        while chunk := response.read(1024 * 1024):
            output.write(chunk)
    tmp.replace(dest)
    return dest


def read_pages(archive: Path) -> dict[str, str]:
    pages = {}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            if not member.isfile() or member.size > 2_000_000:
                continue
            rel = member.name.split("/", 1)[1] if "/" in member.name else member.name
            if rel.startswith(DOCS_ROOT) and rel.endswith(".md"):
                pages[rel] = tar.extractfile(member).read().decode("utf-8", "replace")
    return pages


def process(archive: Path, val_frac: float = 0.1, seed: int = 1337) -> dict:
    return build(archive, read_pages(archive), name=NAME, source_url=SOURCE_URL, revision=REVISION,
                 license_id=LICENSE, data_dir=DATA_DIR, proc_dir=PROC_DIR,
                 purpose="Solana developer knowledge: Solana Dev Skill reference guides",
                 provenance_note="Solana Dev Skill reference prose at the pinned commit; GitHub SPDX and pinned LICENSE verified.",
                 registry_update=update_registry, val_frac=val_frac, seed=seed)


def iter_texts(split: str):
    with (PROC_DIR / f"{split}.jsonl").open(encoding="utf-8") as source:
        for line in source:
            yield json.loads(line)["text"]


if __name__ == "__main__":
    result = process(download())
    print(json.dumps({k: result[k] for k in ("raw_documents", "usable_pages", "kept_documents", "splits")}, indent=2))
