"""Historia pobrań w SQLite. Bezpieczna do użycia z wielu wątków (wspólna blokada)."""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from .ptp_data import ObjectInfo

log = logging.getLogger("nikon.database")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS downloads (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_serial   TEXT    NOT NULL,
    object_key      TEXT    NOT NULL,
    filename        TEXT    NOT NULL,
    kind            TEXT    NOT NULL DEFAULT '',
    size            INTEGER NOT NULL,
    capture_date    TEXT,
    local_path      TEXT    NOT NULL,
    downloaded_at   TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_downloads_key ON downloads(camera_serial, object_key);
CREATE INDEX IF NOT EXISTS idx_downloads_time ON downloads(downloaded_at);
"""


class HistoryDB:
    def __init__(self, path: Path) -> None:
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
        log.info("Baza historii: %s", path)

    def add_download(self, serial: str, info: ObjectInfo, local_path: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO downloads (camera_serial, object_key, filename, kind, size, capture_date, local_path, downloaded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    serial,
                    info.key,
                    info.filename,
                    info.kind,
                    info.compressed_size,
                    info.capture_dt.isoformat(sep=" ") if info.capture_dt else info.capture_date_raw,
                    local_path,
                    datetime.now().isoformat(sep=" ", timespec="seconds"),
                ),
            )
            self._conn.commit()

    def is_downloaded(self, serial: str, key: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM downloads WHERE camera_serial = ? AND object_key = ? LIMIT 1", (serial, key)
            ).fetchone()
        return row is not None

    def downloaded_map(self, serial: str) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT object_key, local_path FROM downloads WHERE camera_serial = ? ORDER BY id", (serial,)
            ).fetchall()
        return {row["object_key"]: row["local_path"] for row in rows}

    def recent(self, limit: int = 1000) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT filename, kind, size, capture_date, local_path, downloaded_at, camera_serial "
                "FROM downloads ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM downloads").fetchone()
        return int(row[0]) if row else 0

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM downloads")
            self._conn.commit()
        log.info("Historia pobrań wyczyszczona")

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
