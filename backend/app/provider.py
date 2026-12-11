from __future__ import annotations

import logging
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import pandas as pd
import yaml
import yfinance as yf
from yfinance.exceptions import YFException

from .cache import CacheStore

LOGGER = logging.getLogger(__name__)
NEW_YORK = ZoneInfo("America/New_York")
SYMBOL_LIST_PATH = Path(__file__).resolve().parents[1] / "config" / "symbols.yaml"
with SYMBOL_LIST_PATH.open(encoding="utf-8") as file:
    LOCAL_SYMBOLS = tuple(str(item).upper() for item in yaml.safe_load(file))


class DataProviderError(RuntimeError):
    """Raised when a market-data provider cannot return required price history."""


class DataProvider(Protocol):
    def get_stock(self, symbol: str) -> dict[str, Any]: ...

    def get_benchmark_histories(
        self, symbols: list[str], period: str
    ) -> dict[str, list[dict[str, Any]]]: ...

    def get_analysis_fundamentals(self, symbol: str) -> dict[str, Any]: ...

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
        record["adj_close"] = _number(row.get("Adj Close"))
        rows.append(record)
    return rows


class YFinanceProvider:
    def __init__(
        self,
        cache: CacheStore,
        stock_ttl: int,
        symbols_ttl: int,
        fallback_symbols_ttl: int,
        benchmark_history_ttl: int = 86_400,
        financials_ttl: int = 21_600,
        financials_fallback_ttl: int = 900,
    ) -> None:
        self.cache = cache
        self.stock_ttl = stock_ttl
        self.symbols_ttl = symbols_ttl
        self.fallback_symbols_ttl = fallback_symbols_ttl
        self.benchmark_history_ttl = benchmark_history_ttl
        self.financials_ttl = financials_ttl
        self.financials_fallback_ttl = financials_fallback_ttl

    def get_stock(self, symbol: str) -> dict[str, Any]:
        symbol = symbol.strip().upper()
        cached = self.cache.get(f"stock:v4:{symbol}")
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
                period="max", interval="1d", auto_adjust=False, actions=False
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

        self.cache.set(f"stock:v4:{symbol}", result, self.stock_ttl)
        return result

    def get_benchmark_histories(
        self, symbols: list[str], period: str
    ) -> dict[str, list[dict[str, Any]]]:
        normalized_symbols = list(
            dict.fromkeys(symbol.strip().upper() for symbol in symbols if symbol.strip())
        )
        histories: dict[str, list[dict[str, Any]]] = {}
        missing_symbols: list[str] = []
        for symbol in normalized_symbols:
            cached = self.cache.get(f"benchmark:v1:{period}:{symbol}")
            if isinstance(cached, list) and cached:
                histories[symbol] = cached
            else:
                missing_symbols.append(symbol)

        if missing_symbols:
            downloaded = self.get_daily_histories(
                missing_symbols,
                period=period,
                batch_size=len(missing_symbols),
            )
            histories.update(downloaded)
            for symbol, history in downloaded.items():
                self.cache.set(
                    f"benchmark:v1:{period}:{symbol}",
                    history,
                    self.benchmark_history_ttl,
                )
        return histories

    def get_analysis_fundamentals(self, symbol: str) -> dict[str, Any]:
        symbol = symbol.strip().upper()
        cache_key = f"analysis-fundamentals:v1:{symbol}"
        cached = self.cache.get(cache_key)
        if isinstance(cached, dict):
            return cached

        ticker = yf.Ticker(symbol)
        warnings: list[str] = []
        quarterly_financials: list[dict[str, Any]] = []
        earnings_dates: list[dict[str, Any]] = []
        try:
            statement = ticker.quarterly_income_stmt
            if statement is not None and not statement.empty:
                quarterly_financials = self._serialize_quarterly_financials(statement)
            else:
                warnings.append("Quarterly revenue and earnings are unavailable.")
        except (ImportError, OSError, ValueError, YFException) as error:
            LOGGER.warning("Yahoo Finance quarterly income statement failed for %s: %s", symbol, error)
            warnings.append("Quarterly revenue and earnings are unavailable.")

        try:
            dates = ticker.get_earnings_dates(limit=20)
            if dates is not None and not dates.empty:
                earnings_dates = self._serialize_earnings_dates(dates)
            else:
                warnings.append("Historical earnings announcement dates are unavailable.")
        except (ImportError, OSError, ValueError, YFException) as error:
            LOGGER.warning("Yahoo Finance earnings dates failed for %s: %s", symbol, error)
            warnings.append("Historical earnings announcement dates are unavailable.")

        result = {
            "quarterly_financials": quarterly_financials,
            "earnings_dates": earnings_dates,
            "fundamental_warnings": list(dict.fromkeys(warnings)),
        }
        ttl = (
            self.financials_ttl
            if quarterly_financials or earnings_dates
            else self.financials_fallback_ttl
        )
        self.cache.set(cache_key, result, ttl)
        return result

    @staticmethod
    def _serialize_quarterly_financials(statement: pd.DataFrame) -> list[dict[str, Any]]:
        revenue_row = next(
            (
                row_name
                for row_name in ("Total Revenue", "Operating Revenue", "Revenue")
                if row_name in statement.index
            ),
            None,
        )
        earnings_row = next(
            (
                row_name
                for row_name in (
                    "Net Income Common Stockholders",
                    "Net Income",
                    "Net Income From Continuing Operations",
                )
                if row_name in statement.index
            ),
            None,
        )
        periods: list[dict[str, Any]] = []
        for timestamp in statement.columns:
            period = pd.Timestamp(timestamp)
            periods.append(
                {
                    "period": period.date().isoformat(),
                    "revenue": _number(statement.at[revenue_row, timestamp])
                    if revenue_row is not None
                    else None,
                    "net_income": _number(statement.at[earnings_row, timestamp])
                    if earnings_row is not None
                    else None,
                }
            )
        return sorted(periods, key=lambda item: item["period"], reverse=True)

    @staticmethod
    def _serialize_earnings_dates(dates: pd.DataFrame) -> list[dict[str, Any]]:
        announcements: list[dict[str, Any]] = []
        for timestamp, row in dates.iterrows():
            date = pd.Timestamp(timestamp)
            date = date.tz_localize(NEW_YORK) if date.tzinfo is None else date.tz_convert(NEW_YORK)
            announcements.append(
                {
                    "date": date.isoformat(timespec="seconds"),
                    "reported_eps": _number(row.get("Reported EPS")),
                }
            )
        return announcements

    def get_daily_histories(
        self,
        symbols: list[str],
        period: str,
        batch_size: int = 100,
    ) -> dict[str, list[dict[str, Any]]]:
        normalized_symbols = list(
            dict.fromkeys(symbol.strip().upper() for symbol in symbols if symbol.strip())
        )
        if not normalized_symbols:
            return {}
        if batch_size <= 0:
            raise ValueError("The history batch size must be positive.")

        histories: dict[str, list[dict[str, Any]]] = {}
        failed_batches = 0
        for offset in range(0, len(normalized_symbols), batch_size):
            batch = normalized_symbols[offset:offset + batch_size]
            try:
                downloaded = yf.download(
                    batch,
                    period=period,
                    interval="1d",
                    auto_adjust=False,
                    actions=False,
                    group_by="ticker",
                    threads=8,
                    progress=False,
                    timeout=20,
                )
            except Exception as error:
                failed_batches += 1
                LOGGER.warning(
                    "Yahoo Finance history batch failed at offset %s: %s",
                    offset,
                    error,
                )
                continue

            if downloaded is None or downloaded.empty:
                failed_batches += 1
                LOGGER.warning(
                    "Yahoo Finance returned no history for batch at offset %s.",
                    offset,
                )
                continue

            for symbol in batch:
                history = self._extract_ticker_history(downloaded, symbol, len(batch))
                if history.empty or "Close" not in history:
                    continue
                closed_history = _closed_daily_history(history)
                if closed_history.empty or not closed_history["Close"].notna().any():
                    continue
                histories[symbol] = _serialize_history(closed_history)

        if not histories:
            raise DataProviderError("No daily price history is available for the index scan.")
        if failed_batches:
            LOGGER.warning(
                "Yahoo Finance index scan had %s failed history batches.",
                failed_batches,
            )
        missing_symbols = len(normalized_symbols) - len(histories)
        if missing_symbols:
            LOGGER.warning(
                "Yahoo Finance history was unavailable for %s of %s index symbols.",
                missing_symbols,
                len(normalized_symbols),
            )
        return histories

    @staticmethod
    def _extract_ticker_history(
        downloaded: pd.DataFrame,
        symbol: str,
        batch_size: int,
    ) -> pd.DataFrame:
        if not isinstance(downloaded.columns, pd.MultiIndex):
            return downloaded if batch_size == 1 else pd.DataFrame()
        for level in range(downloaded.columns.nlevels):
            if symbol in downloaded.columns.get_level_values(level):
                return downloaded.xs(symbol, axis=1, level=level, drop_level=True)
        return pd.DataFrame()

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
