"""Unified SLAB event log: SQLite (WAL), shared by trainer (writer) and API (reader/streamer)."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from packages.common import DB_PATH

CATEGORIES = {"SYSTEM", "GPU", "TRAIN", "RESEARCH", "DATASET", "MEMORY", "EVAL",
              "EVOLUTION", "STORAGE", "CHAIN", "TREASURY", "WARNING", "ERROR",
              "CYCLE", "REPORT"}
SEVERITIES = {"debug", "info", "warning", "error"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  category TEXT NOT NULL,
  severity TEXT NOT NULL,
  message TEXT NOT NULL,
  generation TEXT,
  job TEXT,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_cat ON events(category, id);
"""


class EventStore:
    def __init__(self, path: Path = DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=10, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def emit(self, category: str, message: str, payload: dict | None = None, severity: str = "info",
             generation: str | None = None, job: str | None = None) -> int:
        if category not in CATEGORIES:
            raise ValueError(f"unknown event category {category}")
        if severity not in SEVERITIES:
            raise ValueError(f"unknown severity {severity}")
        cur = self.conn.execute(
            "INSERT INTO events (ts, category, severity, message, generation, job, payload) VALUES (?,?,?,?,?,?,?)",
            (time.time(), category, severity, message, generation, job, json.dumps(payload or {})),
        )
        self.conn.commit()
        return cur.lastrowid

    def since(self, after_id: int = 0, limit: int = 500, category: str | None = None) -> list[dict]:
        sql = "SELECT id, ts, category, severity, message, generation, job, payload FROM events WHERE id > ?"
        args: list = [after_id]
        if category:
            sql += " AND category = ?"
            args.append(category)
        sql += " ORDER BY id LIMIT ?"
        args.append(limit)
        return [self._row(r) for r in self.conn.execute(sql, args)]

    def latest(self, category: str | None = None, limit: int = 200) -> list[dict]:
        sql = "SELECT id, ts, category, severity, message, generation, job, payload FROM events"
        args: list = []
        if category:
            sql += " WHERE category = ?"
            args.append(category)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return [self._row(r) for r in self.conn.execute(sql, args)][::-1]

    @staticmethod
    def _row(r) -> dict:
        return {"id": r[0], "ts": r[1], "category": r[2], "severity": r[3], "message": r[4],
                "generation": r[5], "job": r[6], "payload": json.loads(r[7])}
