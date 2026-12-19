"""Reviewed English OASST2 trees -> plain User/SLAB conversations.

The source revision and Apache-2.0 card license are pinned. One best-ranked,
accepted path is chosen per tree; all turns from one tree stay in one split.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import unicodedata
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from packages.common import DATA_DIR, sha256_file
from packages.datasets.tinystories import EMAIL_RE, PHONE_RE, update_registry

NAME = "OpenAssistant/oasst2"
REVISION = "179dd21fc55192153d94adb0e0ce8f69e222bf75"
LICENSE = "Apache-2.0"
FILE = "2023-11-05_oasst2_ready.trees.jsonl.gz"
SOURCE_URL = f"https://huggingface.co/datasets/{NAME}/resolve/{REVISION}/{FILE}"
RAW_PATH = DATA_DIR / "raw" / f"oasst2-{REVISION[:12]}.trees.jsonl.gz"
PROC_DIR = DATA_DIR / "processed" / "chat_oasst"
RISK_LABELS = ("spam", "not_appropriate", "hate_speech", "sexual_content", "toxicity", "violence", "pii")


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


def _text(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "").replace("\r\n", "\n")
    value = re.sub(r"[\t ]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def reject_reason(message: dict, role: str) -> str | None:
    if message.get("role") != role or message.get("lang") != "en":
        return "non_english_or_role"
    if message.get("deleted") or message.get("review_result") is not True or message.get("synthetic"):
        return "unreviewed_deleted_or_synthetic"
    text = _text(message.get("text", ""))
    if not 8 <= len(text) <= 16000:
        return "length"
    if EMAIL_RE.search(text) or PHONE_RE.search(text):
        return "possible_pii"
    if re.search(r"(?m)^(?:User|SLAB):", text):
        return "role_delimiter_in_text"
    labels = message.get("labels") or {}
    if any((labels.get(label) or {}).get("value", 0) >= 0.5 for label in RISK_LABELS):
        return "risk_label"
    detox = message.get("detoxify") or {}
    if detox.get("toxicity", 0) >= 0.5 or detox.get("severe_toxicity", 0) >= 0.3:
        return "detoxify_toxicity"
    if role == "assistant" and (labels.get("quality") or {}).get("value", 0) < 0.5:
        return "low_quality"
    return None


def _best(children: list[dict], role: str, rejected: dict[str, int]) -> dict | None:
    good = []
    for child in children or []:
        reason = reject_reason(child, role)
        if reason:
            rejected[reason] = rejected.get(reason, 0) + 1
            continue
        rank = child.get("rank")
        quality = ((child.get("labels") or {}).get("quality") or {}).get("value", 0)
        good.append(((rank if isinstance(rank, int) else 10**9, -quality, child.get("message_id", "")), child))
    return min(good, default=(None, None))[1]


def conversation(tree: dict, rejected: dict[str, int] | None = None) -> str | None:
    rejected = rejected if rejected is not None else {}
    node = tree.get("prompt") or {}
    reason = reject_reason(node, "prompter")
    if reason:
        rejected[reason] = rejected.get(reason, 0) + 1
        return None
    turns = [f"User: {_text(node['text'])}"]
    for _ in range(20):
        assistant = _best(node.get("replies", []), "assistant", rejected)
        if assistant is None:
            break
        turns.append(f"SLAB: {_text(assistant['text'])}")
        user = _best(assistant.get("replies", []), "prompter", rejected)
        if user is None:
            break
        turns.append(f"User: {_text(user['text'])}")
        node = user
    if not turns[-1].startswith("SLAB:"):
        turns.pop()  # no assistant reply to the final user turn
    return "\n".join(turns) + "\n" if len(turns) >= 2 else None


def _validation(tree_id: str, seed: int, fraction: float) -> bool:
    digest = hashlib.sha256(f"{seed}:{tree_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 < fraction


def process(archive: Path, val_frac: float = 0.1, seed: int = 1337) -> dict:
    if not 0 < val_frac < 1:
        raise ValueError("val_frac must be between 0 and 1")
    splits = {"train": [], "val": []}
    rejected: dict[str, int] = {}
    seen_trees = set()
    raw_trees = 0
    with gzip.open(archive, "rt", encoding="utf-8") as source:
        for line in source:
            raw_trees += 1
            tree = json.loads(line)
            tree_id = tree.get("message_tree_id")
            if not tree_id or tree_id in seen_trees:
                rejected["duplicate_or_missing_tree_id"] = rejected.get("duplicate_or_missing_tree_id", 0) + 1
                continue
            seen_trees.add(tree_id)
            text = conversation(tree, rejected)
            if not text:
                rejected["no_reviewed_conversation"] = rejected.get("no_reviewed_conversation", 0) + 1
                continue
            splits["val" if _validation(tree_id, seed, val_frac) else "train"].append(text)
    if not splits["train"] or not splits["val"]:
        raise ValueError("conversation-tree split produced an empty train or val set")
    PROC_DIR.mkdir(parents=True, exist_ok=True)
    outputs = {}
    for split, docs in splits.items():
        path = PROC_DIR / f"{split}.jsonl"
        with path.open("w", encoding="utf-8") as output:
            for text in docs:
                output.write(json.dumps({"text": text}, ensure_ascii=False) + "\n")
        outputs[split] = {"path": str(path.relative_to(DATA_DIR)), "examples": len(docs),
                          "chars": sum(map(len, docs)), "sha256": sha256_file(path)}
    manifest = {"name": NAME, "source_url": SOURCE_URL, "revision": REVISION, "license": LICENSE,
                "license_verified_via": "Hugging Face datasets API cardData.license at pinned revision",
                "download_date": datetime.now(timezone.utc).isoformat(),
                "raw_sha256": sha256_file(archive), "raw_bytes": archive.stat().st_size,
                "raw_documents": raw_trees, "kept_documents": sum(len(v) for v in splits.values()),
                "rejected": rejected, "splits": outputs, "split_seed": seed,
                "processing": ["English only", "reviewed accepted nondeleted nonsynthetic turns",
                               "assistant quality >= 0.5", "risk labels < 0.5", "detoxify toxicity < 0.5",
                               "best-ranked assistant at each turn", "one conversation per tree",
                               "val split by message_tree_id"],
                "purpose": "SLAB chat instruction training", "provenance_note": "OpenAssistant human-authored and reviewed conversation trees.",
                "redistribution": "Raw data not redistributed by SLAB; Apache-2.0 attribution: OpenAssistant.",
                "tokens": None}
    update_registry(manifest)
    return manifest


def iter_texts(split: str):
    with (PROC_DIR / f"{split}.jsonl").open(encoding="utf-8") as source:
        for line in source:
            yield json.loads(line)["text"]


if __name__ == "__main__":
    result = process(download())
    print(json.dumps({k: result[k] for k in ("raw_documents", "kept_documents", "rejected", "splits")}, indent=2))
