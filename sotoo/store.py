"""Local intention log (SQLite). Only what's needed: when, where, what, and the outcome."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS intents (
    id             INTEGER PRIMARY KEY,
    ts             REAL    NOT NULL,
    source         TEXT    NOT NULL,
    target         TEXT    NOT NULL,
    decision       TEXT    NOT NULL,
    reason         TEXT,
    intention      TEXT,
    budget_minutes REAL
);
"""


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not path.exists():
                path.touch(mode=0o600)
        # Opened on the daemon's main thread, used from the IPC thread: serialize access.
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute(_SCHEMA)
        self._db.commit()

    def record(
        self,
        *,
        source: str,
        target: str,
        decision: str,
        reason: str | None = None,
        intention: str | None = None,
        budget_minutes: float | None = None,
        ts: float | None = None,
    ) -> int:
        with self._lock:
            return self._insert(ts, source, target, decision, reason, intention, budget_minutes)

    def _insert(self, ts, source, target, decision, reason, intention, budget_minutes) -> int:
        cur = self._db.execute(
            "INSERT INTO intents (ts, source, target, decision, reason, intention, budget_minutes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ts or time.time(), source, target, decision, reason, intention, budget_minutes),
        )
        self._db.commit()
        return cur.lastrowid

    def recent(self, limit: int = 20) -> list[dict]:
        with self._lock:
            return self._recent(limit)

    def _recent(self, limit: int) -> list[dict]:
        cur = self._db.execute(
            "SELECT id, ts, source, target, decision, reason, intention, budget_minutes"
            " FROM intents ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def budgets_since(self, since: float) -> list[dict]:
        """Rows with a time budget recorded after `since` (for re-arming reminders)."""
        with self._lock:
            cur = self._db.execute(
                "SELECT ts, target, decision, intention, budget_minutes FROM intents"
                " WHERE budget_minutes IS NOT NULL AND decision = 'proceed' AND ts >= ?",
                (since,),
            )
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def close(self) -> None:
        with self._lock:
            self._db.close()


def default_store() -> Store:
    from . import paths

    return Store(paths.data_dir() / "intents.db")

