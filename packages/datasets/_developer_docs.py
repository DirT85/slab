"""Shared prose-only processing for pinned Solana developer documentation archives."""
from __future__ import annotations

import hashlib
import json
import random
import re
from datetime import datetime, timezone
from pathlib import Path

from packages.datasets import solana_docs


def prose(md: str) -> tuple[str, str]:
    """Use the Solana docs cleaner, also dropping indented and tilde-fenced code."""
    md = re.sub(r"(?ms)^~~~.*?^~~~\s*$", "", md)
    md = re.sub(r"(?m)^(?: {4}|\t).*$", "", md)
    md = re.sub(r"\{:[a-zA-Z0-9_-]+\}", "", md)  # MDX inline code labels such as {:rs}
    return solana_docs.clean(md)


def build(archive: Path, pages: dict[str, str], *, name: str, source_url: str,
          revision: str, license_id: str, data_dir: Path, proc_dir: Path,
          purpose: str, provenance_note: str, registry_update,
          val_frac: float = 0.1, seed: int = 1337) -> dict:
    if not 0 < val_frac < 1:
        raise ValueError("val_frac must be between 0 and 1")
    if not pages:
        raise ValueError("no documentation pages found at pinned revision")
    candidates = {}
    rejected: dict[str, int] = {}
    for path, raw in sorted(pages.items()):
        title, body = prose(raw)
        docs = []
        for doc in solana_docs.sections(title, body):
            why = solana_docs.reject_reason(doc)
            if why:
                rejected[why] = rejected.get(why, 0) + 1
            else:
                docs.append(doc)
        if docs:
            candidates[path] = docs
    if len(candidates) < 2:
        raise ValueError("need at least two usable pages for page-level validation")
    files = sorted(candidates)
    random.Random(seed).shuffle(files)
    val_files = set(files[:max(1, min(len(files) - 1, round(len(files) * val_frac)))])
    splits = {"train": [], "val": []}
    seen: set[str] = set()
    for path in sorted(candidates):
        for doc in candidates[path]:
            key = hashlib.sha256(doc.casefold().encode()).hexdigest()
            if key in seen:
                rejected["duplicate"] = rejected.get("duplicate", 0) + 1
                continue
            seen.add(key)
            splits["val" if path in val_files else "train"].append(doc)
    if not splits["train"] or not splits["val"]:
        raise ValueError("page-level split produced an empty train or validation set")
    proc_dir.mkdir(parents=True, exist_ok=True)
    outputs = {}
    for split, docs in splits.items():
        path = proc_dir / f"{split}.jsonl"
        with path.open("w", encoding="utf-8") as fh:
            for doc in docs:
                fh.write(json.dumps({"text": doc}, ensure_ascii=False) + "\n")
        outputs[split] = {"path": str(path.relative_to(data_dir)), "examples": len(docs),
                          "chars": sum(map(len, docs)),
                          "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    manifest = {
        "name": name, "source_url": source_url, "revision": revision, "license": license_id,
        "download_date": datetime.now(timezone.utc).isoformat(),
        "raw_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "raw_bytes": archive.stat().st_size, "raw_documents": len(pages),
        "usable_pages": len(candidates), "kept_documents": sum(map(len, splits.values())),
        "rejected": rejected, "splits": outputs, "split_seed": seed,
        "processing": ["strip_front_matter_mdx_jsx_fenced_indented_code_tables", "links_to_text",
                       "drop_urls", "nfkc_normalize", "heading_sections_merged_200_3000",
                       "quality_filter", "pii_regex_filter", "exact_dedupe_casefold",
                       "val_split_by_page_0.1"],
        "purpose": purpose, "provenance_note": provenance_note,
        "redistribution": f"Raw data not redistributed by SLAB; {license_id} applies with source attribution.",
        "tokens": None,
    }
    registry_update(manifest)
    return manifest
