"""SQLite access, migrations, settings key/value storage."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from .util import ensure_dir, iso, utc_now

MIGRATIONS = Path(__file__).with_name("migrations")


class DB:
    def __init__(self, path: Path):
        self.path = Path(path)
        ensure_dir(self.path.parent, 0o700)
        self.migrate()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def migrate(self) -> None:
        with self.connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            applied = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
            for sql_file in sorted(MIGRATIONS.glob("*.sql")):
                if sql_file.name in applied:
                    continue
                conn.executescript(sql_file.read_text(encoding="utf-8"))
                conn.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (sql_file.name, iso(utc_now())),
                )

    def q(self, sql: str, args: Iterable[Any] = ()) -> list[sqlite3.Row]:
        conn = self.connect()
        try:
            return list(conn.execute(sql, tuple(args)))
        finally:
            conn.close()

    def one(self, sql: str, args: Iterable[Any] = ()) -> sqlite3.Row | None:
        conn = self.connect()
        try:
            return conn.execute(sql, tuple(args)).fetchone()
        finally:
            conn.close()

    def save(self, sql: str, args: Iterable[Any] = ()) -> int:
        conn = self.connect()
        try:
            cur = conn.execute(sql, tuple(args))
            return int(cur.lastrowid or 0)
        finally:
            conn.close()

    @contextmanager
    def tx(self, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        """Write transaction. ``immediate=True`` takes the write lock up front."""
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def setting(self, key: str, default: str | None = None) -> str | None:
        row = self.one("SELECT value FROM settings WHERE key = ?", (key,))
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.save(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def get_float(self, key: str, default: float) -> float:
        raw = self.setting(key)
        try:
            return float(raw) if raw is not None else default
        except (TypeError, ValueError):
            return default

    def event(self, kind: str, payload: str = "") -> None:
        self.save(
            "INSERT INTO events(ts, kind, payload_json) VALUES (?, ?, ?)",
            (iso(utc_now()), kind, payload),
        )

    def close(self) -> None:
        # Connections are per-operation; nothing to close.
        return None
