"""Local archive of completed desktop transcripts."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import sys
from typing import Iterator


HISTORY_BYTES = 10_000_000


def history_path() -> Path:
    if sys.platform == "win32":
        folder = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Sayso"
    elif sys.platform == "darwin":
        folder = Path.home() / "Library" / "Application Support" / "Sayso"
    else:
        folder = Path.home() / ".local" / "state" / "sayso"
    return folder / "history.sqlite3"


@dataclass(frozen=True)
class HistoryEntry:
    id: int
    created_at: datetime
    preview: str


class TranscriptHistory:
    def __init__(self, path: Path, limit: int = HISTORY_BYTES):
        self.path = path
        self.limit = limit

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            db.execute("PRAGMA auto_vacuum = FULL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS transcripts (
                    id INTEGER PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    text TEXT NOT NULL,
                    size INTEGER NOT NULL
                )
            """)
            yield db

    def save(self, text: str) -> bool:
        size = len(text.encode("utf-8"))
        if size > self.limit:
            return False
        created_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        with self._connect() as db:
            db.execute("INSERT INTO transcripts (created_at, text, size) VALUES (?, ?, ?)",
                       (created_at, text, size))
            db.execute("""
                DELETE FROM transcripts WHERE id IN (
                    SELECT id FROM (
                        SELECT id, SUM(size) OVER (ORDER BY id DESC) AS retained_bytes
                        FROM transcripts
                    ) WHERE retained_bytes > ?
                )
            """, (self.limit,))
        return True

    def entries(self) -> list[HistoryEntry]:
        with self._connect() as db:
            return [
                HistoryEntry(entry_id, datetime.fromisoformat(created_at), preview)
                for entry_id, created_at, preview in db.execute("""
                    SELECT id, created_at, substr(text, 1, 160)
                    FROM transcripts ORDER BY created_at DESC, id DESC
                """)
            ]

    def text(self, entry_id: int) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT text FROM transcripts WHERE id = ?", (entry_id,)).fetchone()
        return row[0] if row is not None else None

    def delete(self, entry: HistoryEntry) -> bool:
        with self._connect() as db:
            # SQLite can reuse a deleted row ID. Match the entry the user saw.
            result = db.execute(
                "DELETE FROM transcripts WHERE id = ? AND created_at = ?",
                (entry.id, entry.created_at.isoformat(timespec="microseconds")),
            )
            return result.rowcount == 1
