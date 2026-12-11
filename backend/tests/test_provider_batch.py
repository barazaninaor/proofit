from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from backend.app.provider import YFinanceProvider


class MemoryCache:
    def __init__(self) -> None:
        self.entries = {}

    def get(self, _key: str):
        return self.entries.get(_key)

    def set(self, _key: str, _payload, _ttl_seconds: int) -> None:
        self.entries[_key] = _payload


def test_daily_histories_downloads_every_symbol_in_batches(monkeypatch) -> None:
    calls = []

    def fake_download(tickers, **kwargs):
        symbols = list(tickers)
        calls.append((symbols, kwargs))
        fields = ["Open", "High", "Low", "Close", "Volume"]
        columns = pd.MultiIndex.from_product([symbols, fields])
        values = [
            [10, 12, 9, 11, 1000] * len(symbols),
            [11, 13, 10, 12, 1100] * len(symbols),
            [12, 14, 11, 13, 1200] * len(symbols),
        ]
        return pd.DataFrame(
            values,
            index=pd.date_range("2025-01-01", periods=3),
            columns=columns,
        )

    monkeypatch.setattr("backend.app.provider.yf.download", fake_download)
    provider = YFinanceProvider(
        MemoryCache(),
        stock_ttl=900,
        symbols_ttl=86400,
        fallback_symbols_ttl=300,
    )

    histories = provider.get_daily_histories(
        ["aaa", "bbb", "ccc", "aaa"],
        period="6mo",
        batch_size=2,
    )

    assert [symbols for symbols, _kwargs in calls] == [
        ["AAA", "BBB"],
        ["CCC"],
    ]
    assert set(histories) == {"AAA", "BBB", "CCC"}
    assert histories["BBB"][-1]["close"] == 13.0
    assert all(kwargs["interval"] == "1d" for _symbols, kwargs in calls)


def test_daily_histories_drop_the_in_progress_daily_candle(monkeypatch) -> None:
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz: ZoneInfo | None = None) -> datetime:
            return cls(2025, 1, 3, 10, tzinfo=tz or ZoneInfo("America/New_York"))

    fields = ["Open", "High", "Low", "Close", "Volume"]
    columns = pd.MultiIndex.from_product([["AAA"], fields])
    downloaded = pd.DataFrame(
        [[10, 12, 9, 11, 1000], [11, 13, 10, 12, 1100], [12, 14, 11, 13, 1200]],
        index=pd.date_range("2025-01-01", periods=3),
        columns=columns,
    )
    monkeypatch.setattr("backend.app.provider.datetime", FixedDateTime)
    monkeypatch.setattr(
        "backend.app.provider.yf.download",
        lambda *_args, **_kwargs: downloaded,
    )
    provider = YFinanceProvider(
        MemoryCache(),
        stock_ttl=900,
        symbols_ttl=86400,
        fallback_symbols_ttl=300,
    )

    histories = provider.get_daily_histories(["AAA"], period="6mo")

    assert len(histories["AAA"]) == 2
    assert histories["AAA"][-1]["date"] == "2025-01-02"


def test_analysis_fundamentals_serialize_quarters_and_announcement_dates(monkeypatch) -> None:
    income_statement = pd.DataFrame(
        [[125, 100], [20, 10]],
        index=["Total Revenue", "Net Income"],
        columns=pd.to_datetime(["2025-03-31", "2024-03-31"]),
    )
    earnings_dates = pd.DataFrame(
        {"Reported EPS": [1.25]},
        index=pd.DatetimeIndex(["2025-02-25 16:00"], tz="America/New_York"),
    )

    class FakeTicker:
        quarterly_income_stmt = income_statement

        def get_earnings_dates(self, limit):
            assert limit == 20
            return earnings_dates

    cache = MemoryCache()
    monkeypatch.setattr("backend.app.provider.yf.Ticker", lambda _symbol: FakeTicker())
    provider = YFinanceProvider(
        cache,
        stock_ttl=900,
        symbols_ttl=86400,
        fallback_symbols_ttl=300,
    )

    result = provider.get_analysis_fundamentals("test")

    assert result["quarterly_financials"] == [
        {"period": "2025-03-31", "revenue": 125.0, "net_income": 20.0},
        {"period": "2024-03-31", "revenue": 100.0, "net_income": 10.0},
    ]
    assert result["earnings_dates"] == [
        {"date": "2025-02-25T16:00:00-05:00", "reported_eps": 1.25}
    ]
    assert result["fundamental_warnings"] == []
