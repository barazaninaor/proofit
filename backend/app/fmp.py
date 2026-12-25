"""Financial Modeling Prep: report dates, analyst views and economic readings.

The FMP terms allow personal use only and forbid showing the data to other people.
The provider therefore works only on a computer with a key, never on the hosted site,
and its answers stay in the local cache instead of the shared database.
"""
from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .cache import CacheStore
from .provider import _number

LOGGER = logging.getLogger(__name__)
BASE_URL = "https://financialmodelingprep.com/stable/"


class FMPProvider:
    def __init__(self, cache: CacheStore, api_key: str, settings: dict[str, Any], hosted: bool = False) -> None:
        self.cache = cache
        self.settings = settings
        self._key = "" if hosted else api_key.strip()

    @property
    def enabled(self) -> bool:
        return bool(self._key)

    def _get(self, path: str, **query: Any) -> list[dict[str, Any]]:
        """One saved answer per question, because the free plan allows 250 calls a day."""
        if not self.enabled:
            return []
        address = f"{path}?{urlencode(query)}"
        key = f"fmp:v1:{address}"
        saved = self.cache.get(key)
        if isinstance(saved, list):
            return saved
        lifetime, rows = self.settings["cache_seconds"], []
        # The key goes in a header, so it never shows up in an address or a log.
        request = Request(BASE_URL + address, headers={"apikey": self._key, "User-Agent": "Mozilla/5.0"})
        try:
            with urlopen(request, timeout=self.settings["timeout_seconds"]) as response:
                answer = json.loads(response.read().decode("utf-8"))
            rows = [item for item in answer if isinstance(item, dict)] if isinstance(answer, list) else []
        except HTTPError as error:
            # 402 means that the free plan does not cover this stock.
            lifetime = self.settings["not_covered_seconds" if error.code == 402 else "retry_seconds"]
            LOGGER.warning("FMP answered %s for %s.", error.code, path)
        except (OSError, ValueError) as error:
            lifetime = self.settings["retry_seconds"]
            LOGGER.warning("FMP lookup failed for %s: %s", path, type(error).__name__)
        self.cache.set(key, rows, lifetime)
        return rows

    def stock_facts(self, symbol: str, today: date) -> dict[str, Any]:
        """The next report and the analyst view. Empty when the plan does not cover the stock."""
        if not self.enabled:
            return {}
        reports = self._get("earnings", symbol=symbol, limit=4)
        coming = sorted(
            (item for item in reports if item.get("epsActual") is None and str(item.get("date") or "") >= today.isoformat()),
            key=lambda item: item["date"],
        )
        facts: dict[str, Any] = {}
        if coming:
            facts["next_report"] = {
                "date": coming[0]["date"],
                "eps_estimate": _number(coming[0].get("epsEstimated")),
                "revenue_estimate": _number(coming[0].get("revenueEstimated")),
            }
        if not reports:
            # Plan coverage is by stock, so two more calls would be wasted.
            return facts
        for target in self._get("price-target-consensus", symbol=symbol)[:1]:
            facts["targets"] = {name: _number(target.get(field)) for name, field in (
                ("low", "targetLow"), ("median", "targetMedian"), ("high", "targetHigh"))}
        for grades in self._get("grades-consensus", symbol=symbol)[:1]:
            count = {name: int(_number(grades.get(name)) or 0) for name in ("strongBuy", "buy", "hold", "sell", "strongSell")}
            facts["grades"] = {
                "buy": count["strongBuy"] + count["buy"], "hold": count["hold"], "sell": count["sell"] + count["strongSell"],
            }
        return facts

    def economy(self, today: date) -> dict[str, Any]:
        """Latest monthly readings. The dates of coming announcements need a paid plan."""
        def readings(name: str, years_back: int = 0) -> dict[str, float]:
            # One answer covers a year at most, so the year before needs its own question.
            end = date(today.year - years_back, today.month, 1) if years_back else today
            start = date(end.year - 1, end.month, 1)
            rows = self._get("economic-indicators", name=name, **{"from": start.isoformat(), "to": end.isoformat()})
            values = {str(row.get("date") or "")[:7]: _number(row.get("value")) for row in rows}
            return {month: value for month, value in values.items() if month and value is not None}

        if not self.enabled:
            return {}
        result: dict[str, Any] = {}
        prices, jobless, rate = readings("CPI", 1) | readings("CPI"), readings("unemploymentRate"), readings("federalFunds")
        if prices:
            month = max(prices)
            before = prices.get(f"{int(month[:4]) - 1}{month[4:]}")
            if before:
                result["inflation"] = {"month": month, "value": round((prices[month] / before - 1) * 100, 1)}
        for name, series in (("unemployment", jobless), ("fed_rate", rate)):
            if series:
                result[name] = {"month": max(series), "value": series[max(series)]}
        return result
