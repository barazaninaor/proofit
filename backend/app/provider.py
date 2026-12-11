from __future__ import annotations

import logging
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf
import yaml

from backend.app.cache import SQLiteCache

LOGGER = logging.getLogger(__name__)
NEW_YORK = ZoneInfo("America/New_York")
SYMBOL_LIST_PATH = Path(__file__).resolve().parents[1] / "config" / "symbols.yaml"
with SYMBOL_LIST_PATH.open(encoding="utf-8") as file:
    LOCAL_SYMBOLS = tuple(str(item).upper() for item in yaml.safe_load(file))


class DataProviderError(RuntimeError):
    """Raised when a market-data provider cannot return required price history."""


class DataProvider(Protocol):
    def get_stock(self, symbol: str) -> dict[str, Any]: ...

    def search_symbols(self, query: str) -> dict[str, Any]: ...


def _number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _closed_daily_history(history: pd.DataFrame) -> pd.DataFrame:
    if history.empty:
        return history
    now = datetime.now(NEW_YORK)
    last_session = history.index[-1]
    session_date = last_session.date()
    if session_date == now.date() and now.hour < 16:
        return history.iloc[:-1]
    if session_date == now.date() and now.hour == 16 and now.minute < 15:
        return history.iloc[:-1]
    return history


def _serialize_history(history: pd.DataFrame) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for timestamp, row in history.iterrows():
        record: dict[str, Any] = {"date": timestamp.date().isoformat()}
        for field in ("Open", "High", "Low", "Close", "Volume"):
            record[field.lower()] = _number(row.get(field))
        rows.append(record)
    return rows


class YFinanceProvider:
    def __init__(
        self,
        cache: SQLiteCache,
        stock_ttl: int,
        symbols_ttl: int,
        fallback_symbols_ttl: int,
    ) -> None:
        self.cache = cache
        self.stock_ttl = stock_ttl
        self.symbols_ttl = symbols_ttl
        self.fallback_symbols_ttl = fallback_symbols_ttl

    def get_stock(self, symbol: str) -> dict[str, Any]:
        symbol = symbol.strip().upper()
        cached = self.cache.get(f"stock:v2:{symbol}")
        if cached is not None:
            return cached

        ticker = yf.Ticker(symbol)
        warnings: list[str] = []
        try:
            info = ticker.get_info()
        except Exception as error:
            LOGGER.warning("Yahoo Finance profile lookup failed for %s: %s", symbol, error)
            info = {}
            warnings.append("Company profile data could not be retrieved from Yahoo Finance.")

        try:
            history = ticker.history(
                period="2y", interval="1d", auto_adjust=False, actions=False
            )
        except Exception as error:
            LOGGER.error("Yahoo Finance price history failed for %s: %s", symbol, error)
            raise DataProviderError(f"Could not load price data for {symbol}.") from error

        history = _closed_daily_history(history)
        if history.empty or "Close" not in history or not history["Close"].notna().any():
            raise DataProviderError(f"No closing-price history is available for {symbol}.")

        rows = _serialize_history(history)
        if len(rows) < 2:
            raise DataProviderError(f"Not enough completed candles are available for {symbol}.")

        short_pct = _number(info.get("shortPercentOfFloat"))
        float_shares = _number(info.get("floatShares"))
        shares_short = _number(info.get("sharesShort"))
        if short_pct is not None:
            short_pct = short_pct * 100 if abs(short_pct) <= 1 else short_pct
        elif shares_short is not None and float_shares:
            short_pct = shares_short / float_shares * 100

        now = datetime.now(NEW_YORK)
        week = now.strftime("%G-W%V")
        self.cache.save_short_snapshot(
            symbol,
            week,
            short_pct,
            shares_short,
            now.isoformat(timespec="seconds"),
        )

        result = {
            "symbol": symbol,
            "name": info.get("shortName") or info.get("longName") or symbol,
            "exchange": info.get("exchange"),
            "quote_type": info.get("quoteType"),
            "sector": info.get("sector"),
            "industry": info.get("industry"),
            "market_cap": _number(info.get("marketCap")),
            "shares_outstanding": _number(info.get("sharesOutstanding")),
            "float_shares": float_shares,
            "shares_short": shares_short,
            "short_percent_float": short_pct,
            "trailing_pe": _number(info.get("trailingPE")),
            "forward_pe": _number(info.get("forwardPE")),
            "beta": _number(info.get("beta")),
            "target_mean_price": _number(info.get("targetMeanPrice")),
            "52_week_high": _number(info.get("fiftyTwoWeekHigh")),
            "52_week_low": _number(info.get("fiftyTwoWeekLow")),
            "history": rows,
            "warnings": warnings,
        }
        try:
            result["news"] = self._get_news(ticker)
        except Exception as error:
            LOGGER.warning("Yahoo Finance news lookup failed for %s: %s", symbol, error)
            result["news"] = []
            result["warnings"].append("News is unavailable from the current data provider.")

        self.cache.set(f"stock:v2:{symbol}", result, self.stock_ttl)
        return result

    def search_symbols(self, query: str) -> dict[str, Any]:
        query = query.strip().upper()
        if not query:
            return {"matches": [], "source": "local", "warning": None}
        cached = self.cache.get(f"symbols:v2:{query}")
        if cached is not None:
            return cached

        local_matches = [
            {"symbol": symbol, "name": symbol, "exchange": "US"}
            for symbol in LOCAL_SYMBOLS
            if symbol.startswith(query)
        ]
        try:
            results = yf.Search(query, max_results=30, news_count=0).quotes
        except Exception as error:
            LOGGER.warning("Yahoo Finance symbol search failed for %s: %s", query, error)
            response = {
                "matches": local_matches[:12],
                "source": "local",
                "warning": "Yahoo search is currently unavailable; showing matches from the local symbol list.",
            }
            self.cache.set(f"symbols:v2:{query}", response, self.fallback_symbols_ttl)
            return response

        remote_matches = [
            {
                "symbol": str(item["symbol"]).upper(),
                "name": str(item.get("shortname") or item.get("longname") or item["symbol"]),
                "exchange": str(item.get("exchange") or ""),
            }
            for item in results
            if item.get("symbol")
            and str(item["symbol"]).upper().startswith(query)
            and item.get("quoteType") == "EQUITY"
        ]
        seen = {item["symbol"] for item in remote_matches}
        matches = (remote_matches + [item for item in local_matches if item["symbol"] not in seen])[:12]
        source = "yahoo" if remote_matches else "local"
        response = {
            "matches": matches,
            "source": source,
            "warning": None if source == "yahoo" else "No Yahoo results found; showing matches from the local symbol list.",
        }
        ttl = self.symbols_ttl if source == "yahoo" else self.fallback_symbols_ttl
        self.cache.set(f"symbols:v2:{query}", response, ttl)
        return response

    @staticmethod
    def _get_news(ticker: yf.Ticker) -> list[dict[str, str]]:
        news: list[dict[str, str]] = []
        for item in ticker.news[:8]:
            content = item.get("content", item)
            title = content.get("title")
            if not title:
                continue
            canonical_url = content.get("canonicalUrl") or {}
            publisher = content.get("provider", {})
            news.append(
                {
                    "title": str(title),
                    "publisher": str(publisher.get("displayName") or ""),
                    "url": str(canonical_url.get("url") or content.get("link") or ""),
                }
            )
        return news
