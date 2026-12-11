from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import sleep

from backend.app import main


def _report(
    symbol: str, change_percent: float, relative_volume: float, date: str = "2026-03-20"
) -> dict:
    return {
        "symbol": symbol,
        "change_percent": change_percent,
        "relative_volume": relative_volume,
        "history": [{"date": date}],
        "weekly_history": [],
    }


def test_market_scan_checks_complete_index_and_filters_daily_signals(monkeypatch) -> None:
    class MemoryCache:
        def __init__(self) -> None:
            self.values = {}
            self.lock = Lock()
            self.constituents = [
                {"ticker": ticker, "company_name": ticker, "sector": "Test"}
                for ticker in ("WIN", "SMALL-MOVE", "LOW-VOLUME", "LOSS", "NO-DATA")
            ]

        def get(self, _key: str):
            with self.lock:
                return self.values.get(_key)

        def set(self, key: str, payload, _ttl_seconds: int) -> None:
            with self.lock:
                self.values[key] = payload

        def get_sp500_stocks(self):
            return self.constituents

    histories = {
        symbol: [
            {
                "date": "2026-03-19",
                "open": 10,
                "high": 11,
                "low": 9,
                "close": 10,
                "volume": 100,
            },
            {
                "date": date,
                "open": 10,
                "high": 12,
                "low": 9,
                "close": 11,
                "volume": 100,
            },
        ]
        for symbol, date in [
            ("WIN", "2026-03-20"),
            ("SMALL-MOVE", "2026-03-20"),
            ("LOW-VOLUME", "2026-03-21"),
            ("LOSS", "2026-03-20"),
        ]
    }
    signals = {
        "WIN": (6.0, 1.4),
        "SMALL-MOVE": (4.9, 2.0),
        "LOW-VOLUME": (8.0, 1.0),
        "LOSS": (-7.0, 1.2),
    }
    test_cache = MemoryCache()
    monkeypatch.setattr(main, "cache", test_cache)
    history_calls = []

    def get_daily_histories(*_args, **_kwargs):
        sleep(0.02)
        history_calls.append(True)
        return histories

    monkeypatch.setattr(
        main.provider,
        "get_daily_histories",
        get_daily_histories,
    )
    monkeypatch.setattr(
        main,
        "analyze_stock",
        lambda stock, _config: {
            **stock,
            "change_percent": signals[stock["symbol"]][0],
            "relative_volume": signals[stock["symbol"]][1],
            "price": stock["history"][-1]["close"],
        },
    )
    monkeypatch.setattr(main, "CONFIG", {
        "market_movers": {
            "min_daily_move_percent": 5,
            "min_relative_volume": 1.0,
            "universe_filter": "idx_sp500",
            "universe_label": "S&P 500",
            "minimum_constituents": 5,
            "history_period": "6mo",
            "history_batch_size": 100,
        },
        "indicators": {"average_volume_period": 63},
        "cache": {"market_scan_seconds": 900},
    })

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _index: main.hot(symbols=None), range(2)))
    result = results[0]

    assert [stock["symbol"] for stock in result["stocks"]] == ["WIN", "LOSS"]
    assert results[1] == result
    assert len(history_calls) == 1
    assert result["as_of"] == "2026-03-21"
    assert result["market_scan"] == {
        "universe": "S&P 500",
        "universe_size": 5,
        "scanned_count": 4,
        "unavailable_count": 1,
        "minimum_daily_move_percent": 5.0,
        "minimum_relative_volume": 1.0,
    }
