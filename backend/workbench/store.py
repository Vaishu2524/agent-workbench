"""Runs and their events, kept in SQLite so a page reload or a second viewer sees the full trace."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, question TEXT NOT NULL, model TEXT NOT NULL,
  status TEXT NOT NULL, answer TEXT, reason TEXT,
  steps INTEGER, tool_calls INTEGER, errors INTEGER,
  created_at REAL NOT NULL, finished_at REAL
);
CREATE TABLE IF NOT EXISTS events (
  run_id TEXT NOT NULL REFERENCES runs(id), seq INTEGER NOT NULL,
  type TEXT NOT NULL, data TEXT NOT NULL, ts REAL NOT NULL,
  PRIMARY KEY (run_id, seq)
);
"""


class Store:
    def __init__(self, path: Path | str):
        self.con = sqlite3.connect(str(path), check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)
        self.lock = threading.Lock()

    def create_run(self, question: str, model: str) -> str:
        run_id = uuid.uuid4().hex[:12]
        with self.lock, self.con:
            self.con.execute("INSERT INTO runs (id, question, model, status, created_at) VALUES (?, ?, ?, 'running', ?)",
                             (run_id, question, model, time.time()))
        return run_id

    def add_event(self, run_id: str, event: dict) -> dict:
        with self.lock, self.con:
            seq = self.con.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM events WHERE run_id = ?", (run_id,)).fetchone()[0]
            event = {**event, "seq": seq}
            self.con.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?)",
                             (run_id, seq, event["type"], json.dumps(event), time.time()))
        return event

    def finish_run(self, run_id: str, status: str, answer: str | None, reason: str | None,
                   steps: int, tool_calls: int, errors: int) -> None:
        with self.lock, self.con:
            self.con.execute("UPDATE runs SET status=?, answer=?, reason=?, steps=?, tool_calls=?, errors=?, "
                             "finished_at=? WHERE id=?",
                             (status, answer, reason, steps, tool_calls, errors, time.time(), run_id))

    def get_run(self, run_id: str) -> dict | None:
        row = self.con.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def list_runs(self, limit: int = 20) -> list[dict]:
        rows = self.con.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def events(self, run_id: str, after: int = 0) -> list[dict]:
        rows = self.con.execute("SELECT data FROM events WHERE run_id = ? AND seq > ? ORDER BY seq",
                                (run_id, after)).fetchall()
        return [json.loads(r[0]) for r in rows]
