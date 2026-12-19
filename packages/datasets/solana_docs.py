"""Solana validator/protocol docs (Anza, Apache-2.0) as a SLAB training corpus.

Pinned to one commit of github.com/anza-xyz/docs.anza.xyz. Prose only: front matter, MDX
imports/JSX and code blocks are stripped; markdown links keep their text, bare URLs are removed.
Docs are split into heading sections, merged into ~600-3000 character examples. The val split is
by source FILE (whole pages held out), so evaluation measures generalisation, not memorised pages.
Output: data/processed/solana_docs/{train,val}.jsonl + an entry in data/dataset_registry.json.
"""
from __future__ import annotations

import hashlib
import io
import json
import random
import re
import tarfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from packages.common import DATA_DIR
from packages.datasets.tinystories import EMAIL_RE, PHONE_RE, normalize, update_registry

NAME = "anza-xyz/docs.anza.xyz"
REVISION = "a76070548c25de791bf064c01cdeaee94c861301"
SOURCE_URL = f"https://codeload.github.com/anza-xyz/docs.anza.xyz/tar.gz/{REVISION}"
LICENSE = "Apache-2.0"
RAW_PATH = DATA_DIR / "raw" / f"docs.anza.xyz-{REVISION[:12]}.tar.gz"
PROC_DIR = DATA_DIR / "processed" / "solana_docs"
MIN_CHARS, MAX_CHARS = 200, 3000


def download(dest: Path = RAW_PATH) -> Path:
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    with urllib.request.urlopen(SOURCE_URL, timeout=60) as r, open(tmp, "wb") as f:
        f.write(r.read())
    tmp.rename(dest)
    return dest


def read_pages(archive: Path) -> dict[str, str]:
    """Read .md/.mdx files from the archive in memory (nothing is extracted to disk)."""
    pages = {}
    with tarfile.open(archive, "r:gz") as tar:
        for m in tar.getmembers():
            if not m.isfile() or not re.search(r"\.mdx?$", m.name):
                continue
            rel = m.name.split("/", 1)[1] if "/" in m.name else m.name
            if not rel.startswith("src/"):
                continue
            pages[rel] = tar.extractfile(m).read().decode("utf-8", "replace")
    return pages


FRONT_RE = re.compile(r"\A---\n.*?\n---\n", re.S)
FENCE_RE = re.compile(r"```.*?```", re.S)
LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
URL_ANY = re.compile(r"https?://\S+")
JSX_RE = re.compile(r"</?[A-Z][^>]*>|<[a-z]+[^>]*/>|</?(?:div|span|br|img|details|summary|a|em|strong|b|i|sup|sub|code|p|table|tr|td|th|ul|li)[^>]*>")


def clean(md: str) -> tuple[str, str]:
    title = ""
    fm = FRONT_RE.match(md)
    if fm:
        t = re.search(r"^title:\s*['\"]?(.+?)['\"]?\s*$", fm.group(0), re.M)
        title = t.group(1) if t else ""
        md = md[fm.end():]
    md = FENCE_RE.sub("", md)
    md = "\n".join(ln for ln in md.split("\n") if not re.match(r"^\s*(import|export)\s", ln))
    md = JSX_RE.sub("", md)
    md = LINK_RE.sub(r"\1", md)
    md = URL_ANY.sub("", md)
    md = re.sub(r"`([^`]*)`", r"\1", md)
    md = re.sub(r"^\s*\|.*\|\s*$", "", md, flags=re.M)  # tables are mostly symbols
    md = re.sub(r"^:::.*$", "", md, flags=re.M)  # admonition fences
    return title, md


def reflow(text: str) -> str:
    """Join hard-wrapped lines inside a paragraph; keep list items and headings on their own line."""
    paras = []
    for para in re.split(r"\n\s*\n", text):
        lines, cur = [], ""
        for ln in para.split("\n"):
            ln = ln.strip()
            if not ln:
                continue
            if cur and not re.match(r"^([-*+]|\d+[.)])\s", ln):
                cur += " " + ln
            else:
                if cur:
                    lines.append(cur)
                cur = ln
        if cur:
            lines.append(cur)
        if lines:
            paras.append("\n".join(lines))
    return "\n".join(paras)


def sections(title: str, md: str) -> list[str]:
    parts, cur = [], []
    for ln in md.split("\n"):
        if re.match(r"^#{1,4}\s", ln) and cur:
            parts.append("\n".join(cur))
            cur = []
        cur.append(re.sub(r"^#{1,4}\s*", "", ln) + ("\n" if re.match(r"^#{1,4}\s", ln) else ""))
    if cur:
        parts.append("\n".join(cur))
    out, buf = [], ""
    for p in (normalize(reflow(x)) for x in parts):
        if not p:
            continue
        if buf and len(buf) + len(p) + 1 > MAX_CHARS:
            out.append(buf)
            buf = ""
        buf = f"{buf}\n{p}" if buf else p
    if buf:
        out.append(buf)
    head = f"{title}\n" if title else ""
    return [head + x if not x.startswith(title) else x for x in out]


def reject_reason(doc: str) -> str | None:
    if len(doc) < MIN_CHARS:
        return "too_short"
    if len(doc) > MAX_CHARS * 2:
        return "too_long"
    if "�" in doc:
        return "malformed_encoding"
    if EMAIL_RE.search(doc) or PHONE_RE.search(doc):
        return "possible_pii"
    if sum(c.isalpha() for c in doc) / len(doc) < 0.55:
        return "low_alpha_ratio"
    return None


def process(archive: Path, val_frac: float = 0.1, seed: int = 1337) -> dict:
    pages = read_pages(archive)
    files = sorted(pages)
    random.Random(seed).shuffle(files)
    n_val = max(1, round(len(files) * val_frac))
    val_files = set(files[:n_val])
    rejected: dict[str, int] = {}
    seen: set[str] = set()
    splits = {"train": [], "val": []}
    for f in sorted(pages):
        title, body = clean(pages[f])
        for doc in sections(title, body):
            why = reject_reason(doc)
            key = hashlib.sha256(doc.casefold().encode()).hexdigest()
            if not why and key in seen:
                why = "duplicate"
            if why:
                rejected[why] = rejected.get(why, 0) + 1
                continue
            seen.add(key)
            splits["val" if f in val_files else "train"].append(doc)
    PROC_DIR.mkdir(parents=True, exist_ok=True)
    out = {}
    for name, docs in splits.items():
        p = PROC_DIR / f"{name}.jsonl"
        with open(p, "w", encoding="utf-8") as fh:
            for d in docs:
                fh.write(json.dumps({"text": d}, ensure_ascii=False) + "\n")
        out[name] = {"path": str(p.relative_to(DATA_DIR)), "examples": len(docs),
                     "chars": sum(map(len, docs)),
                     "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
    manifest = {
        "name": NAME, "source_url": SOURCE_URL, "revision": REVISION, "license": LICENSE,
        "download_date": datetime.now(timezone.utc).isoformat(),
        "raw_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "raw_bytes": archive.stat().st_size, "raw_documents": len(pages),
        "kept_documents": sum(len(v) for v in splits.values()), "rejected": rejected,
        "splits": out, "split_seed": seed,
        "processing": ["strip_front_matter_mdx_jsx_code_tables", "links_to_text", "drop_urls",
                       "nfkc_normalize", "heading_sections_merged_200_3000", "quality_filter",
                       "pii_regex_filter", "exact_dedupe_casefold", "val_split_by_page_0.1"],
        "purpose": "Solana knowledge: first domain-learning objective for the autonomous cycle (M2)",
        "provenance_note": "Human-written Solana validator/protocol documentation by Anza.",
        "redistribution": "Raw data not redistributed by SLAB; Apache-2.0 applies (attribution: Anza).",
        "tokens": None,
    }
    update_registry(manifest)
    return manifest


def iter_texts(split: str):
    with open(PROC_DIR / f"{split}.jsonl", encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)["text"]


if __name__ == "__main__":
    m = process(download())
    print(json.dumps({k: m[k] for k in ("raw_documents", "kept_documents", "rejected", "splits")}, indent=2))
