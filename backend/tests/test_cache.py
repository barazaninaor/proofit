from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest

from backend.app import cache as cache_module
from backend.app.cache import PostgresCache, SQLiteCache


class FakeCursor:
    def __init__(
        self,
        row: tuple[Any, ...] | None = None,
        statements: list[tuple[str, tuple[Any, ...]]] | None = None,
    ) -> None:
        self.row = row
        self.statements = statements

    def __enter__(self) -> FakeCursor:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.row

    def executemany(
        self, statement: str, parameters: list[tuple[Any, ...]]
    ) -> None:
        if self.statements is not None:
            self.statements.extend((statement, values) for values in parameters)


class FakeConnection:
    def __init__(
        self,
        statements: list[tuple[str, tuple[Any, ...]]],
        select_row: tuple[Any, ...] | None,
    ) -> None:
        self.statements = statements
        self.select_row = select_row

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(
        self, statement: str, parameters: tuple[Any, ...] = ()
    ) -> FakeCursor:
        self.statements.append((statement, parameters))
        if statement.lstrip().startswith("SELECT payload"):
            return FakeCursor(self.select_row, self.statements)
        return FakeCursor()

    def cursor(self) -> FakeCursor:
        return FakeCursor(statements=self.statements)


def test_postgres_cache_creates_tables_and_uses_postgres_queries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statements: list[tuple[str, tuple[Any, ...]]] = []
    cached_payload = {"symbol": "TEST"}

    def fake_connect(dsn: str, *, connect_timeout: int) -> FakeConnection:
        assert dsn == "postgresql://localhost/proofit"
        assert connect_timeout == 15
        return FakeConnection(
            statements,
            (json.dumps(cached_payload), time.time() + 60),
        )

    monkeypatch.setattr(cache_module.psycopg, "connect", fake_connect)

    cache = PostgresCache("postgres://localhost/proofit")
    assert cache.get("stock:TEST") == cached_payload
    cache.set("stock:TEST", cached_payload, 60)
    cache.save_short_snapshot("TEST", "2026-W50", 12.5, 1_000_000, "2026-12-11T12:00:00")
    cache.sync_sp500_stocks(
        [("AAA", "Alpha, Inc.", "Technology")],
        "2026-12-11T12:00:00+00:00",
    )

    queries = [statement.upper() for statement, _ in statements]
    assert any("CREATE TABLE IF NOT EXISTS CACHE_ENTRIES" in query for query in queries)
    assert any("CREATE TABLE IF NOT EXISTS SHORT_INTEREST_SNAPSHOTS" in query for query in queries)
    assert any("ON CONFLICT(CACHE_KEY) DO UPDATE" in query for query in queries)
    assert any("SHORT_INTEREST_SNAPSHOTS.SHORT_PERCENT_FLOAT IS NULL" in query for query in queries)
    assert any("ON CONFLICT (TICKER) DO UPDATE" in query for query in queries)
    assert all("?" not in query for query in queries)


def test_postgres_cache_deletes_expired_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statements: list[tuple[str, tuple[Any, ...]]] = []

    def fake_connect(dsn: str, *, connect_timeout: int) -> FakeConnection:
        return FakeConnection(statements, (json.dumps({"symbol": "TEST"}), time.time() - 1))

    monkeypatch.setattr(cache_module.psycopg, "connect", fake_connect)

    cache = PostgresCache("postgresql://localhost/proofit")

    assert cache.get("stock:TEST") is None
    assert any(
        statement.startswith("DELETE FROM cache_entries")
        for statement, _ in statements
    )


def test_sqlite_stock_sync_upserts_current_constituents_and_preserves_old_stocks(
    tmp_path: Path,
) -> None:
    cache = SQLiteCache(tmp_path / "market.sqlite3")

    cache.sync_sp500_stocks(
        [("AAA", "Alpha, Inc.", "Technology"), ("BBB", "Beta, Inc.", "Finance")],
        "2026-12-01T00:00:00+00:00",
    )
    cache.sync_sp500_stocks(
        [("BBB", "Beta Corporation", "Financials"), ("CCC", "Gamma, Inc.", "Health")],
        "2027-01-01T00:00:00+00:00",
    )

    assert cache.get_universe_sync("sp500") == "2027-01-01T00:00:00+00:00"
    assert cache.get_sp500_stocks() == [
        {"ticker": "BBB", "company_name": "Beta Corporation", "sector": "Financials"},
        {"ticker": "CCC", "company_name": "Gamma, Inc.", "sector": "Health"},
    ]
    with sqlite3.connect(tmp_path / "market.sqlite3") as connection:
        old_stock = connection.execute(
            "SELECT company_name, is_sp500 FROM stocks WHERE ticker = 'AAA'"
        ).fetchone()
    assert old_stock == ("Alpha, Inc.", 0)
