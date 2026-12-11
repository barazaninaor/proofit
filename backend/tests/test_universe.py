from datetime import datetime, timezone

from backend.app import universe
from backend.app.universe import parse_sp500_constituents, sync_sp500_if_due


def test_parse_constituents_normalizes_dotted_tickers_and_requires_full_table() -> None:
    html = """
    <table id="constituents">
      <tr><th>Symbol</th><th>Security</th><th>GICS Sector</th></tr>
      <tr><td>BRK.B</td><td>Berkshire Hathaway Inc.</td><td>Financials</td></tr>
      <tr><td>BF.B</td><td>Brown-Forman Corporation</td><td>Consumer Staples</td></tr>
    </table>
    """

    assert parse_sp500_constituents(html, minimum_count=2) == [
        ("BRK-B", "Berkshire Hathaway Inc.", "Financials"),
        ("BF-B", "Brown-Forman Corporation", "Consumer Staples"),
    ]


def test_monthly_sync_updates_when_due_and_skips_second_run(monkeypatch) -> None:
    class MemoryStore:
        last_synced_at = None
        synced: list[tuple[list[tuple[str, str, str]], str]] = []

        def get_universe_sync(self, _universe: str) -> str | None:
            return self.last_synced_at

        def sync_sp500_stocks(
            self, stocks: list[tuple[str, str, str]], synced_at: str
        ) -> None:
            self.synced.append((stocks, synced_at))
            self.last_synced_at = synced_at

    store = MemoryStore()
    stocks = [("AAA", "Alpha, Inc.", "Technology")]
    monkeypatch.setattr(universe, "fetch_sp500_constituents", lambda _minimum: stocks)
    first_run = datetime(2026, 12, 11, tzinfo=timezone.utc)

    assert sync_sp500_if_due(store, minimum_count=1, now=first_run)
    assert not sync_sp500_if_due(
        store,
        minimum_count=1,
        now=datetime(2026, 12, 31, tzinfo=timezone.utc),
    )
    assert sync_sp500_if_due(
        store,
        minimum_count=1,
        now=datetime(2027, 1, 1, tzinfo=timezone.utc),
    )
    assert len(store.synced) == 2
