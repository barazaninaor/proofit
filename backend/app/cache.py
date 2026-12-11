from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Protocol

import psycopg


class CacheStore(Protocol):
    def get(self, key: str) -> Any | None: ...

    def set(self, key: str, payload: Any, ttl_seconds: int) -> None: ...

    def save_short_snapshot(
        self,
        symbol: str,
        week: str,
        short_percent_float: float | None,
        shares_short: float | None,
        captured_at: str,
    ) -> None: ...


class SQLiteCache:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS cache_entries (
                        cache_key TEXT PRIMARY KEY,
                        payload TEXT NOT NULL,
                        expires_at REAL NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS short_interest_snapshots (
                        symbol TEXT NOT NULL,
                        week TEXT NOT NULL,
                        short_percent_float REAL,
                        shares_short REAL,
                        captured_at TEXT NOT NULL,
                        PRIMARY KEY (symbol, week)
                    )
                    """
                )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=15)

    def get(self, key: str) -> Any | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT payload, expires_at FROM cache_entries WHERE cache_key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return None
            payload, expires_at = row
            if expires_at <= time.time():
                connection.execute(
                    "DELETE FROM cache_entries WHERE cache_key = ?", (key,)
                )
                connection.commit()
                return None
            return json.loads(payload)

    def set(self, key: str, payload: Any, ttl_seconds: int) -> None:
        encoded = json.dumps(payload, allow_nan=False)
        with closing(self._connect()) as connection:
            with connection:
                connection.execute(
                    """
                    INSERT INTO cache_entries (cache_key, payload, expires_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        payload = excluded.payload,
                        expires_at = excluded.expires_at
                    """,
                    (key, encoded, time.time() + ttl_seconds),
                )

    def save_short_snapshot(
        self,
        symbol: str,
        week: str,
        short_percent_float: float | None,
        shares_short: float | None,
        captured_at: str,
    ) -> None:
        with closing(self._connect()) as connection:
            with connection:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO short_interest_snapshots
                    (symbol, week, short_percent_float, shares_short, captured_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (symbol, week, short_percent_float, shares_short, captured_at),
                )


class PostgresCache:
    def __init__(self, database_url: str) -> None:
        normalized_url = database_url.strip()
        if not normalized_url:
            raise ValueError("DATABASE_URL must not be empty.")
        if normalized_url.startswith("postgres://"):
            normalized_url = "postgresql://" + normalized_url[len("postgres://") :]
        self.database_url = normalized_url
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS cache_entries (
                    cache_key TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    expires_at DOUBLE PRECISION NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS short_interest_snapshots (
                    symbol TEXT NOT NULL,
                    week TEXT NOT NULL,
                    short_percent_float DOUBLE PRECISION,
                    shares_short DOUBLE PRECISION,
                    captured_at TEXT NOT NULL,
                    PRIMARY KEY (symbol, week)
                )
                """
            )

    def _connect(self) -> psycopg.Connection[Any]:
        return psycopg.connect(self.database_url, connect_timeout=15)

    def get(self, key: str) -> Any | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload, expires_at FROM cache_entries WHERE cache_key = %s",
                (key,),
            ).fetchone()
            if row is None:
                return None
            payload, expires_at = row
            if expires_at <= time.time():
                connection.execute(
                    "DELETE FROM cache_entries WHERE cache_key = %s", (key,)
                )
                return None
            return json.loads(payload)

    def set(self, key: str, payload: Any, ttl_seconds: int) -> None:
        encoded = json.dumps(payload, allow_nan=False)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO cache_entries (cache_key, payload, expires_at)
                VALUES (%s, %s, %s)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload = excluded.payload,
                    expires_at = excluded.expires_at
                """,
                (key, encoded, time.time() + ttl_seconds),
            )

    def save_short_snapshot(
        self,
        symbol: str,
        week: str,
        short_percent_float: float | None,
        shares_short: float | None,
        captured_at: str,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO short_interest_snapshots
                (symbol, week, short_percent_float, shares_short, captured_at)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT(symbol, week) DO NOTHING
                """,
                (symbol, week, short_percent_float, shares_short, captured_at),
            )
