from __future__ import annotations

import json
import time
from datetime import date
from typing import Any

import yfinance as yf


SYMBOLS = ("AAPL", "MSFT", "NVDA", "AMZN", "JPM", "JNJ", "XOM", "KO", "TSLA", "SPY")
INFO_FIELDS = (
    "shortName",
    "exchange",
    "quoteType",
    "sector",
    "industry",
    "marketCap",
    "sharesOutstanding",
    "floatShares",
    "sharesShort",
    "shortPercentOfFloat",
    "trailingPE",
    "forwardPE",
    "beta",
    "fiftyTwoWeekHigh",
    "fiftyTwoWeekLow",
)


def has_value(value: Any) -> bool:
    if value is None:
        return False
    try:
        return bool(value == value)
    except (TypeError, ValueError):
        return True


def main() -> None:
    results: list[dict[str, Any]] = []
    for symbol in SYMBOLS:
        ticker = yf.Ticker(symbol)
        try:
            info = ticker.get_info()
        except Exception as error:
            info = {}
            info_error = f"{type(error).__name__}: {error}"
        else:
            info_error = None

        try:
            history = ticker.history(period="6mo", interval="1d", auto_adjust=True)
            history_fields = {
                name: bool(name in history.columns and history[name].notna().any())
                for name in ("Open", "High", "Low", "Close", "Volume")
            }
            latest_session = (
                history.index[-1].date().isoformat() if not history.empty else None
            )
        except Exception as error:
            history_fields = {name: False for name in ("Open", "High", "Low", "Close", "Volume")}
            latest_session = None
            history_error = f"{type(error).__name__}: {error}"
        else:
            history_error = None

        results.append(
            {
                "symbol": symbol,
                "info_fields": {field: has_value(info.get(field)) for field in INFO_FIELDS},
                "history_fields": history_fields,
                "latest_session": latest_session,
                "info_error": info_error,
                "history_error": history_error,
            }
        )
        time.sleep(0.3)

    fields = (*INFO_FIELDS, "Open", "High", "Low", "Close", "Volume")
    coverage = {
        field: sum(
            bool(result["info_fields"].get(field) or result["history_fields"].get(field))
            for result in results
        )
        for field in fields
    }
    report = {
        "checked_at": date.today().isoformat(),
        "symbols_checked": len(results),
        "field_coverage_count": coverage,
        "results": results,
    }
    print(json.dumps(report, indent=2))

    if not any(result["history_fields"]["Close"] for result in results):
        raise SystemExit("Data validation failed: no usable daily closing prices returned.")


if __name__ == "__main__":
    main()
