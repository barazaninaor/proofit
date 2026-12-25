from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Protocol

import psycopg

DAILY_SCREENS_TABLE = """
CREATE TABLE IF NOT EXISTS daily_screens (
    session_date TEXT NOT NULL,
    screen_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (session_date, screen_id)
)
"""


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

    def get_universe_sync(self, universe: str) -> str | None: ...

    def sync_sp500_stocks(
        self, stocks: list[tuple[str, str, str]], synced_at: str
    ) -> None: ...

    def get_sp500_stocks(self) -> list[dict[str, str]]: ...

    def get_short_snapshots(self, symbol: str, limit: int = 26) -> list[dict[str, Any]]: ...

    def save_screen(self, session: str, screen_id: str, payload: Any) -> None: ...

    def get_screens(self, sessions: list[str]) -> dict[str, dict[str, Any]]: ...

    def get_screen_sessions(self, limit: int) -> list[str]: ...

    def prune_screens(self, keep_sessions: int) -> None: ...


class SQLiteCache:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            with connection:
                connection.execute(DAILY_SCREENS_TABLE)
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
                    CREATE TABLE IF NOT EXISTS stocks (
                        ticker TEXT PRIMARY KEY,
                        company_name TEXT NOT NULL,
                        sector TEXT NOT NULL,
                        is_sp500 INTEGER NOT NULL DEFAULT 0,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS universe_sync_metadata (
                        universe TEXT PRIMARY KEY,
                        last_synced_at TEXT NOT NULL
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
                    INSERT INTO short_interest_snapshots
                    (symbol, week, short_percent_float, shares_short, captured_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(symbol, week) DO UPDATE SET
                        short_percent_float = excluded.short_percent_float,
                        shares_short = excluded.shares_short,
                        captured_at = excluded.captured_at
                    WHERE short_interest_snapshots.short_percent_float IS NULL
                    """,
                    (symbol, week, short_percent_float, shares_short, captured_at),
                )

    def get_universe_sync(self, universe: str) -> str | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT last_synced_at FROM universe_sync_metadata WHERE universe = ?",
                (universe,),
            ).fetchone()
        return str(row[0]) if row else None

    def sync_sp500_stocks(
        self, stocks: list[tuple[str, str, str]], synced_at: str
    ) -> None:
        with closing(self._connect()) as connection:
            with connection:
                connection.execute("UPDATE stocks SET is_sp500 = 0 WHERE is_sp500 = 1")
                connection.executemany(
                    """
                    INSERT INTO stocks
                    (ticker, company_name, sector, is_sp500, updated_at)
                    VALUES (?, ?, ?, 1, ?)
                    ON CONFLICT(ticker) DO UPDATE SET
                        company_name = excluded.company_name,
                        sector = excluded.sector,
                        is_sp500 = 1,
                        updated_at = excluded.updated_at
                    """,
                    [(ticker, name, sector, synced_at) for ticker, name, sector in stocks],
                )
                connection.execute(
                    """
                    INSERT INTO universe_sync_metadata (universe, last_synced_at)
                    VALUES ('sp500', ?)
                    ON CONFLICT(universe) DO UPDATE SET
                        last_synced_at = excluded.last_synced_at
                    """,
                    (synced_at,),
                )

    def get_sp500_stocks(self) -> list[dict[str, str]]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT ticker, company_name, sector
                FROM stocks
                WHERE is_sp500 = 1
                ORDER BY ticker
                """
            ).fetchall()
        return [
            {"ticker": str(ticker), "company_name": str(name), "sector": str(sector)}
            for ticker, name, sector in rows
        ]

    def get_short_snapshots(self, symbol: str, limit: int = 26) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection:
            with connection:
                rows = connection.execute(
                    """
                    SELECT week, short_percent_float, shares_short
                    FROM short_interest_snapshots WHERE symbol = ?
                    ORDER BY week DESC LIMIT ?
                    """,
                    (symbol, limit),
                ).fetchall()
        return [
            {"week": week, "short_percent_float": percent, "shares_short": shares}
            for week, percent, shares in reversed(rows)
        ]

    def save_screen(self, session: str, screen_id: str, payload: Any) -> None:
        encoded = json.dumps(payload, allow_nan=False)
        with closing(self._connect()) as connection:
            with connection:
                connection.execute(
                    """
                    INSERT INTO daily_screens (session_date, screen_id, payload)
                    VALUES (?, ?, ?)
                    ON CONFLICT (session_date, screen_id) DO UPDATE SET payload = excluded.payload
                    """,
                    (session, screen_id, encoded),
                )

    def get_screens(self, sessions: list[str]) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {session: {} for session in sessions}
        if not sessions:
            return result
        marks = ", ".join(["?"] * len(sessions))
        with closing(self._connect()) as connection:
            with connection:
                rows = connection.execute(
                    f"SELECT session_date, screen_id, payload FROM daily_screens WHERE session_date IN ({marks})",
                    tuple(sessions),
                ).fetchall()
        for session, screen_id, payload in rows:
            result[session][screen_id] = json.loads(payload)
        return result

    def get_screen_sessions(self, limit: int) -> list[str]:
        """Sessions whose scan finished, newest first."""
        with closing(self._connect()) as connection:
            with connection:
                rows = connection.execute(
                    """
                    SELECT session_date FROM daily_screens WHERE screen_id = '_summary'
                    ORDER BY session_date DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [str(row[0]) for row in rows]

    def prune_screens(self, keep_sessions: int) -> None:
        kept = self.get_screen_sessions(keep_sessions)
        if len(kept) < keep_sessions:
            return
        with closing(self._connect()) as connection:
            with connection:
                connection.execute("DELETE FROM daily_screens WHERE session_date < ?", (kept[-1],))


class PostgresCache:
    def __init__(self, database_url: str) -> None:
        normalized_url = database_url.strip()
        if not normalized_url:
            raise ValueError("DATABASE_URL must not be empty.")
        if normalized_url.startswith("postgres://"):
            normalized_url = "postgresql://" + normalized_url[len("postgres://") :]
        self.database_url = normalized_url
        with self._connect() as connection:
            connection.execute(DAILY_SCREENS_TABLE)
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
                CREATE TABLE IF NOT EXISTS stocks (
                    ticker TEXT PRIMARY KEY,
                    company_name TEXT NOT NULL,
                    sector TEXT NOT NULL,
                    is_sp500 BOOLEAN NOT NULL DEFAULT FALSE,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            connection.execute(
                """
                ALTER TABLE stocks
                    ADD COLUMN IF NOT EXISTS is_sp500 BOOLEAN NOT NULL DEFAULT FALSE,
                    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS universe_sync_metadata (
                    universe TEXT PRIMARY KEY,
                    last_synced_at TIMESTAMPTZ NOT NULL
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
                ON CONFLICT(symbol, week) DO UPDATE SET
                    short_percent_float = excluded.short_percent_float,
                    shares_short = excluded.shares_short,
                    captured_at = excluded.captured_at
                WHERE short_interest_snapshots.short_percent_float IS NULL
                """,
                (symbol, week, short_percent_float, shares_short, captured_at),
            )

    def get_universe_sync(self, universe: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT last_synced_at FROM universe_sync_metadata WHERE universe = %s",
                (universe,),
            ).fetchone()
        return row[0].isoformat() if row else None

    def sync_sp500_stocks(
        self, stocks: list[tuple[str, str, str]], synced_at: str
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE stocks SET is_sp500 = FALSE WHERE is_sp500 = TRUE"
            )
            with connection.cursor() as cursor:
                cursor.executemany(
                    """
                    INSERT INTO stocks
                        (ticker, company_name, sector, is_sp500, updated_at)
                    VALUES (%s, %s, %s, TRUE, %s)
                    ON CONFLICT (ticker) DO UPDATE SET
                        company_name = EXCLUDED.company_name,
                        sector = EXCLUDED.sector,
                        is_sp500 = TRUE,
                        updated_at = EXCLUDED.updated_at
                    """,
                    [(ticker, name, sector, synced_at) for ticker, name, sector in stocks],
                )
            connection.execute(
                """
                INSERT INTO universe_sync_metadata (universe, last_synced_at)
                VALUES ('sp500', %s)
                ON CONFLICT (universe) DO UPDATE SET
                    last_synced_at = EXCLUDED.last_synced_at
                """,
                (synced_at,),
            )

    def get_sp500_stocks(self) -> list[dict[str, str]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT ticker, company_name, sector
                FROM stocks
                WHERE is_sp500 = TRUE
                ORDER BY ticker
                """
            ).fetchall()
        return [
            {"ticker": str(ticker), "company_name": str(name), "sector": str(sector)}
            for ticker, name, sector in rows
        ]

    def get_short_snapshots(self, symbol: str, limit: int = 26) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT week, short_percent_float, shares_short
                FROM short_interest_snapshots WHERE symbol = %s
                ORDER BY week DESC LIMIT %s
                """,
                (symbol, limit),
            ).fetchall()
        return [
            {"week": week, "short_percent_float": percent, "shares_short": shares}
            for week, percent, shares in reversed(rows)
        ]

    def save_screen(self, session: str, screen_id: str, payload: Any) -> None:
        encoded = json.dumps(payload, allow_nan=False)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO daily_screens (session_date, screen_id, payload)
                VALUES (%s, %s, %s)
                ON CONFLICT (session_date, screen_id) DO UPDATE SET payload = excluded.payload
                """,
                (session, screen_id, encoded),
            )

    def get_screens(self, sessions: list[str]) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {session: {} for session in sessions}
        if not sessions:
            return result
        marks = ", ".join(["%s"] * len(sessions))
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT session_date, screen_id, payload FROM daily_screens WHERE session_date IN ({marks})",
                tuple(sessions),
            ).fetchall()
        for session, screen_id, payload in rows:
            result[session][screen_id] = json.loads(payload)
        return result

    def get_screen_sessions(self, limit: int) -> list[str]:
        """Sessions whose scan finished, newest first."""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT session_date FROM daily_screens WHERE screen_id = '_summary'
                ORDER BY session_date DESC LIMIT %s
                """,
                (limit,),
            ).fetchall()
        return [str(row[0]) for row in rows]

    def prune_screens(self, keep_sessions: int) -> None:
        kept = self.get_screen_sessions(keep_sessions)
        if len(kept) < keep_sessions:
            return
        with self._connect() as connection:
            connection.execute("DELETE FROM daily_screens WHERE session_date < %s", (kept[-1],))
