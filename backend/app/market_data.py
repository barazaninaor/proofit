"""Whole-market data for the daily scan: quotes, short-interest sets and candles."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import yfinance as yf
from yfinance import EquityQuery
from yfinance.exceptions import YFRateLimitError

from .cache import CacheStore
from .provider import (
    DOWNLOAD_LOCK,
    NEW_YORK,
    DataProviderError,
    YFinanceProvider,
    _closed_daily_history,
    _number,
    _serialize_history,
)

LOGGER = logging.getLogger(__name__)
PAGE_SIZE = 250
SECTORS = (
    "Technology", "Healthcare", "Financial Services", "Industrials", "Consumer Cyclical", "Energy",
    "Communication Services", "Consumer Defensive", "Basic Materials", "Real Estate", "Utilities",
)


def _day(value: Any, scale: int = 1) -> str | None:
    number = _number(value)
    if number is None:
        return None
    # Yahoo uses negative timestamps for companies listed before 1970.
    return (pd.Timestamp("1970-01-01", tz="UTC") + pd.Timedelta(seconds=number / scale)).tz_convert(NEW_YORK).date().isoformat()


def market_is_open(now: datetime | None = None) -> bool:
    current = (now or datetime.now(timezone.utc)).astimezone(NEW_YORK)
    minutes = current.hour * 60 + current.minute
    return current.weekday() < 5 and 9 * 60 + 30 <= minutes < 16 * 60 + 15


class MarketDataSource:
    def __init__(self, cache: CacheStore, settings: dict[str, Any], volume_minimum: float) -> None:
        self.cache = cache
        self.settings = settings
        self.volume_minimum = volume_minimum

    def _wait_out_limit(self, read: Callable[[], Any]) -> Any:
        """A shared server is often limited, so a scan waits and asks again before it gives up."""
        for _attempt in range(self.settings["rate_limit_retries"]):
            try:
                return read()
            except YFRateLimitError:
                LOGGER.warning("Yahoo Finance asked the scan to wait.")
                time.sleep(self.settings["rate_limit_pause_seconds"])
        return read()

    def last_session(self) -> str:
        """Date of the last completed session, taken from SPY."""
        history = self._wait_out_limit(
            lambda: yf.Ticker("SPY").history(period="10d", interval="1d", auto_adjust=False, actions=False)
        )
        closed = _closed_daily_history(history)
        if closed.empty:
            raise DataProviderError("The last market session could not be read.")
        return closed.index[-1].date().isoformat()

    def _query(self, *extra: EquityQuery) -> list[dict[str, Any]]:
        filters = [
            EquityQuery("eq", ["region", "us"]),
            EquityQuery("is-in", ["exchange", *self.settings["exchanges"]]),
            EquityQuery("gte", ["avgdailyvol3m", self.volume_minimum]),
            EquityQuery("gte", ["intradayprice", self.settings["minimum_price"]]),
            EquityQuery("gte", ["intradaymarketcap", self.settings["minimum_market_cap"]]),
            *extra,
        ]
        quotes: list[dict[str, Any]] = []
        while True:
            page = self._page(EquityQuery("and", filters), len(quotes))
            found = page.get("quotes") or []
            quotes.extend(found)
            if not found or len(quotes) >= int(page.get("total") or 0):
                return quotes

    def _page(self, query: EquityQuery, offset: int) -> dict[str, Any]:
        for attempt in range(3):
            try:
                return self._wait_out_limit(lambda: yf.screen(
                    query, size=PAGE_SIZE, offset=offset, sortField="intradaymarketcap", sortAsc=False
                ))
            except YFRateLimitError as error:
                raise DataProviderError("Yahoo Finance is limiting this server. The next check tries again.") from error
            except Exception as error:
                LOGGER.warning("Market query failed (attempt %s): %s", attempt + 1, error)
                time.sleep(2 * (attempt + 1))
        raise DataProviderError("Yahoo Finance did not answer the market query.")

    def universe(self) -> dict[str, dict[str, Any]]:
        stocks: dict[str, dict[str, Any]] = {}
        for sector in SECTORS:
            for quote in self._query(EquityQuery("eq", ["sector", sector])):
                symbol = str(quote.get("symbol") or "").upper()
                price = _number(quote.get("regularMarketPrice"))
                if not symbol or not price:
                    continue
                stocks[symbol] = {
                    "symbol": symbol,
                    "name": quote.get("longName") or quote.get("shortName") or symbol,
                    "sector": sector,
                    "exchange": quote.get("fullExchangeName"),
                    "price": price,
                    "change_percent": _number(quote.get("regularMarketChangePercent")),
                    "previous_close": _number(quote.get("regularMarketPreviousClose")),
                    "open": _number(quote.get("regularMarketOpen")),
                    "day_high": _number(quote.get("regularMarketDayHigh")),
                    "day_low": _number(quote.get("regularMarketDayLow")),
                    "volume": _number(quote.get("regularMarketVolume")),
                    "average_volume": _number(quote.get("averageDailyVolume3Month")),
                    "market_cap": _number(quote.get("marketCap")),
                    "shares_outstanding": _number(quote.get("sharesOutstanding")),
                    "year_high": _number(quote.get("fiftyTwoWeekHigh")),
                    "year_low": _number(quote.get("fiftyTwoWeekLow")),
                    "sma50": _number(quote.get("fiftyDayAverage")),
                    "sma200": _number(quote.get("twoHundredDayAverage")),
                    "first_trade_date": _day(quote.get("firstTradeDateMilliseconds"), 1000),
                    "next_earnings": _day(quote.get("earningsTimestampStart")),
                }
        if not stocks:
            raise DataProviderError("Yahoo Finance returned no stocks for the market scan.")
        return stocks

    def symbols_where(self, field: str, minimum: float) -> set[str]:
        try:
            return {str(q["symbol"]).upper() for q in self._query(EquityQuery("gte", [field, minimum])) if q.get("symbol")}
        except ValueError as error:
            LOGGER.warning("Market filter %s is unavailable: %s", field, error)
            return set()

    def histories(self, symbols: list[str]) -> Iterator[tuple[str, list[dict[str, Any]], list[dict[str, Any]]]]:
        """Yield candles and splits batch by batch, so memory stays small."""
        size, pause = self.settings["history_batch_size"], self.settings["pause_seconds"]
        for offset in range(0, len(symbols), size):
            missing = symbols[offset:offset + size]
            for attempt in range(3):
                found = self._history_batch(missing)
                yield from found
                received = {item[0] for item in found}
                # A few gaps are normal. Many at once mean that Yahoo asked for a pause.
                enough = len(received) >= len(missing) * 0.8
                missing = [symbol for symbol in missing if symbol not in received]
                if enough:
                    break
                LOGGER.warning("Yahoo returned no candles for %s of %s stocks.", len(missing), size)
                if attempt < 2:
                    time.sleep(self.settings["rate_limit_pause_seconds"])
            time.sleep(pause)

    def _history_batch(self, batch: list[str]) -> list[tuple[str, list[dict[str, Any]], list[dict[str, Any]]]]:
        try:
            with DOWNLOAD_LOCK:
                frame = yf.download(
                    batch, period=self.settings["history_period"], interval="1d", auto_adjust=False,
                    actions=True, group_by="ticker", threads=8, progress=False, timeout=20,
                )
        except Exception as error:
            LOGGER.warning("A batch of the scan failed: %s", error)
            return []
        if frame is None or frame.empty:
            return []
        found = []
        for symbol in batch:
            part = YFinanceProvider._extract_ticker_history(frame, symbol, len(batch))
            if part.empty or "Close" not in part:
                continue
            part = _closed_daily_history(part.dropna(subset=["Close"]))
            if len(part) < 2:
                continue
            splits = part["Stock Splits"] if "Stock Splits" in part else pd.Series(dtype="float64")
            splits = splits[splits.fillna(0) != 0]
            found.append((symbol, _serialize_history(part), [
                {"date": when.date().isoformat(), "ratio": float(ratio)} for when, ratio in splits.items()
            ]))
        return found

    def details(self, symbol: str) -> dict[str, Any]:
        """Float, short interest and growth, which the market query does not return."""
        key = f"screen-info:v1:{symbol}"
        cached = self.cache.get(key)
        if isinstance(cached, dict):
            return cached
        try:
            info = yf.Ticker(symbol).get_info() or {}
        except YFRateLimitError:
            time.sleep(self.settings["rate_limit_pause_seconds"])
            info = yf.Ticker(symbol).get_info() or {}
        result = short_fields(info) | {
            "industry": info.get("industry"),
            "float_shares": _number(info.get("floatShares")),
            "beta": _number(info.get("beta")),
            "revenue_growth_percent": _percent(info.get("revenueGrowth")),
            "dividend_yield": _number(info.get("dividendYield")) or 0.0 if info.get("quoteType") else None,
            "trailing_pe": _number(info.get("trailingPE")),
            "trailing_eps": _number(info.get("trailingEps")),
        }
        if info.get("quoteType"):
            self.cache.set(key, result, self.settings["info_cache_seconds"])
        return result


def _percent(value: Any) -> float | None:
    number = _number(value)
    return None if number is None else round(number * 100, 2)


def short_fields(info: dict[str, Any]) -> dict[str, Any]:
    shares, before = _number(info.get("sharesShort")), _number(info.get("sharesShortPriorMonth"))
    percent = _percent(info.get("shortPercentOfFloat"))
    floating = _number(info.get("floatShares"))
    if percent is None and shares is not None and floating:
        percent = round(shares / floating * 100, 2)
    return {
        "short_percent_float": percent,
        "shares_short": shares,
        "shares_short_prior": before,
        "short_change_percent": round((shares / before - 1) * 100, 2) if shares is not None and before else None,
        "days_to_cover": _number(info.get("shortRatio")),
        "short_date": _day(info.get("dateShortInterest")),
    }
