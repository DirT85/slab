"""Keep recent chats on this machine (run/chat_log/, git-ignored) so answers can be reviewed and tested.

One JSON line per question; files older than KEEP_DAYS are deleted. Sessions are stored as a short
hash, never the raw session id. Nothing here leaves the machine.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parents[2] / "run" / "chat_log"
KEEP_DAYS = 7


def record(channel: str, session: str | None, question: str, answer: str, label: str = "", source: str | None = None):
    import os
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return  # tests must not fill the real log
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        day = time.strftime("%Y-%m-%d")
        row = {"ts": round(time.time()), "channel": channel,
               "session": hashlib.sha256((session or "").encode()).hexdigest()[:10] if session else None,
               "q": question[:2000], "a": (answer or "")[:4000], "label": label, "source": source}
        with open(LOG_DIR / f"{day}.jsonl", "a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        cutoff = time.time() - KEEP_DAYS * 86400
        for old in LOG_DIR.glob("*.jsonl"):
            if old.stat().st_mtime < cutoff:
                old.unlink(missing_ok=True)
    except OSError:
        pass  # logging must never break a chat
