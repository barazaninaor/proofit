from __future__ import annotations

import math
from typing import Any

import pandas as pd


def _round(value: float | None, digits: int = 2) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, digits)


def _performance(closes: list[float], sessions: int) -> float | None:
    if len(closes) <= sessions or closes[-sessions - 1] == 0:
        return None
    return _round((closes[-1] / closes[-sessions - 1] - 1) * 100)


def _market_cap_class(value: float | None, criteria: dict[str, Any]) -> str | None:
    if value is None:
        return None
    tiers = criteria["market_cap"]
    if value >= tiers["mega_min"]:
        return "Mega Cap"
    if value >= tiers["large_min"]:
        return "Large Cap"
    if value >= tiers["medium_min"]:
        return "Medium Cap"
    if value >= tiers["small_min"]:
        return "Small Cap"
    return "Tiny Cap"


def _pivot_levels(candle: dict[str, Any]) -> dict[str, float | None]:
    high = candle.get("high")
    low = candle.get("low")
    close = candle.get("close")
    if high is None or low is None or close is None:
        return {key: None for key in ("pivot", "r1", "r2", "s1", "s2")}

    pivot = (float(high) + float(low) + float(close)) / 3
    return {
        "pivot": _round(pivot),
        "r1": _round(2 * pivot - float(low)),
        "r2": _round(pivot + float(high) - float(low)),
        "s1": _round(2 * pivot - float(high)),
        "s2": _round(pivot - float(high) + float(low)),
    }


def analyze_stock(stock: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    criteria = config["criteria"]
    indicator_settings = config["indicators"]
    history = stock["history"]
    closes = [float(row["close"]) for row in history if row.get("close") is not None]
    latest = history[-1]
    previous = history[-2]
    close = latest.get("close")
    previous_close = previous.get("close")
    change_pct = (
        _round((close / previous_close - 1) * 100)
        if close is not None and previous_close
        else None
    )

    volume_period = indicator_settings["average_volume_period"]
    volumes = [
        float(row["volume"])
        for row in history[-volume_period:]
        if row.get("volume") is not None and row["volume"] >= 0
    ]
    average_volume = _round(sum(volumes) / len(volumes), 0) if volumes else None
    latest_volume = latest.get("volume")
    relative_volume = (
        _round(latest_volume / average_volume, 2)
        if latest_volume is not None and average_volume
        else None
    )

    highs = [float(row["high"]) for row in history[-252:] if row.get("high") is not None]
    lows = [float(row["low"]) for row in history[-252:] if row.get("low") is not None]
    year_high = stock.get("52_week_high") or (max(highs) if highs else None)
    year_low = stock.get("52_week_low") or (min(lows) if lows else None)
    year_range_ratio = (
        _round(year_high / year_low, 2)
        if year_high is not None and year_low is not None and year_low > 0
        else None
    )

    moving_averages = {
        str(period): (
            _round(sum(closes[-period:]) / period)
            if len(closes) >= period
            else None
        )
        for period in indicator_settings["moving_average_periods"]
    }
    short_period = indicator_settings["trend_short_period"]
    long_period = indicator_settings["trend_long_period"]
    sma50 = moving_averages.get(str(short_period))
    sma200 = moving_averages.get(str(long_period))
    if close is None or sma50 is None or sma200 is None:
        trend = None
    elif close > sma50 > sma200:
        trend = "Rising"
    elif close < sma50 < sma200:
        trend = "Falling"
    else:
        trend = "Mixed"

    atr_period = indicator_settings["atr_period"]
    atr_window = history[-atr_period:]
    atr14 = None
    if len(atr_window) == atr_period and all(
        row.get("high") is not None and row.get("low") is not None
        for row in atr_window
    ):
        atr14 = _round(
            (
                max(float(row["high"]) for row in atr_window)
                - min(float(row["low"]) for row in atr_window)
            )
            / atr_period
        )
    support_period = indicator_settings["support_resistance_period"]
    support_window = history[-support_period:]
    support_20d = None
    resistance_20d = None
    if len(support_window) == support_period and all(
        row.get("high") is not None and row.get("low") is not None
        for row in support_window
    ):
        support_20d = _round(min(float(row["low"]) for row in support_window))
        resistance_20d = _round(max(float(row["high"]) for row in support_window))
    pivot_levels = _pivot_levels(latest)
    annual_high = stock.get("52_week_high") or (max(highs) if highs else None)
    annual_low = stock.get("52_week_low") or (min(lows) if lows else None)

    enriched = {
        **stock,
        "price": close,
        "previous_close": previous_close,
        "change_percent": change_pct,
        "volume": latest_volume,
        "average_volume_3m": average_volume,
        "relative_volume": relative_volume,
        "year_high": annual_high,
        "year_low": annual_low,
        "year_range_ratio": year_range_ratio,
        "distance_from_year_high_percent": (
            _round((close / annual_high - 1) * 100)
            if close is not None and annual_high
            else None
        ),
        "distance_from_year_low_percent": (
            _round((close / annual_low - 1) * 100)
            if close is not None and annual_low
            else None
        ),
        "performance": {
            "week": _performance(closes, 5),
            "month": _performance(closes, 21),
            "quarter": _performance(closes, 63),
            "half_year": _performance(closes, 126),
            "year": _performance(closes, 252),
        },
        "sma50": sma50,
        "sma200": sma200,
        "trend": trend,
        "atr14": atr14,
        "support_20d": support_20d,
        "resistance_20d": resistance_20d,
        "pivot_levels": pivot_levels,
        "indicator_settings": indicator_settings,
        "market_cap_class": _market_cap_class(stock.get("market_cap"), criteria),
        "history": history[-indicator_settings["chart_history_period"] :],
    }
    for field in (
        "exchange",
        "market_cap",
        "shares_outstanding",
        "float_shares",
        "shares_short",
        "short_percent_float",
        "trailing_pe",
        "forward_pe",
        "beta",
        "target_mean_price",
        "sector",
        "industry",
        "news",
    ):
        enriched.setdefault(field, None if field != "news" else [])
    enriched["analysis_sections"] = _analysis_sections(enriched, criteria)
    return enriched


def _metric(
    label: str, value: Any, note: str | None = None, source: str | None = None
) -> dict[str, Any]:
    return {"label": label, "value": value, "note": note, "source": source}


def _analysis_sections(stock: dict[str, Any], criteria: dict[str, Any]) -> list[dict[str, Any]]:
    performances = stock["performance"]
    high_short = (
        stock["short_percent_float"] is not None
        and stock["short_percent_float"] > criteria["short_percent_float_watch"]
    )
    low_float = (
        stock["float_shares"] is not None
        and stock["float_shares"] < criteria["float_shares_watch"]
    )
    low_volume = (
        stock["average_volume_3m"] is not None
        and stock["average_volume_3m"] < criteria["average_volume_3m_min"]
    )
    price_note = (
        "Below the course threshold; requires special consideration."
        if stock["price"] is not None
        and stock["price"] < criteria["price_below_usd"]
        else None
    )
    return [
        {
            "id": "identity",
            "title": "Stock profile and liquidity",
            "items": [
                _metric("Symbol", stock["symbol"], source="Yahoo Finance"),
                _metric("Exchange", stock.get("exchange")),
                _metric("Closing price", stock["price"], price_note, "Completed daily candle"),
                _metric("Market capitalization", stock.get("market_cap"), stock["market_cap_class"]),
                _metric("Market cap category", stock["market_cap_class"]),
                _metric("Shares outstanding", stock.get("shares_outstanding")),
                _metric(
                    "Float",
                    stock.get("float_shares"),
                    "Below 50 million, per the course threshold." if low_float else None,
                ),
                _metric("Latest daily volume", stock["volume"]),
                _metric(
                    "3-month average volume",
                    stock["average_volume_3m"],
                    "Below 250,000, per the course threshold." if low_volume else None,
                ),
                _metric("Relative volume", stock["relative_volume"], "Latest volume / 3-month average"),
                _metric("52-week range (high / low)", stock["year_range_ratio"]),
                _metric(
                    f"ATR {stock['indicator_settings']['atr_period']} (course definition)",
                    stock["atr14"],
                    f"(Highest high − lowest low over {stock['indicator_settings']['atr_period']} sessions) ÷ {stock['indicator_settings']['atr_period']}",
                ),
                _metric("Beta", stock.get("beta")),
                _metric("Sector", stock.get("sector")),
                _metric("Industry", stock.get("industry")),
                _metric("Chart direction", stock["trend"], "Trend compares price with SMA50 and SMA50 with SMA200."),
            ],
        },
        {
            "id": "performance",
            "title": "Performance, trend, and comparisons",
            "items": [
                _metric("Weekly performance", performances["week"]),
                _metric("Monthly performance", performances["month"]),
                _metric("Quarterly performance", performances["quarter"]),
                _metric("6-month performance", performances["half_year"]),
                _metric("Annual performance", performances["year"]),
                _metric(
                    f"{stock['indicator_settings']['trend_short_period']}-day moving average",
                    stock["sma50"],
                ),
                _metric(
                    f"{stock['indicator_settings']['trend_long_period']}-day moving average",
                    stock["sma200"],
                ),
                _metric("52-week high", stock["year_high"]),
                _metric("52-week low", stock["year_low"]),
                _metric("Distance from 52-week high (%)", stock["distance_from_year_high_percent"]),
                _metric("Distance from 52-week low (%)", stock["distance_from_year_low_percent"]),
                _metric("Market correlation (SPY)", None, "Not calculated yet."),
                _metric("Sector ETF correlation", None, "Not calculated yet."),
                _metric("Peer comparison", None, "Select peers manually to compare."),
                _metric("Revenue / earnings trend", None, "Unavailable from the current data provider."),
                _metric("Historical earnings reaction", None, "Historical verification is required."),
            ],
        },
        {
            "id": "company",
            "title": "Company, valuation, and events",
            "items": [
                _metric("Business overview / SWOT", None, "Complete after researching the company; no details are inferred."),
                _metric("Forward valuation (Forward P/E)", stock.get("forward_pe")),
                _metric("Trailing valuation (Trailing P/E)", stock.get("trailing_pe")),
                _metric("Average analyst price target", stock.get("target_mean_price")),
                _metric("Notable investor activity", None, "Unavailable."),
                _metric("Potential acquisition", None, "Unavailable; absence of data does not rule out an event."),
                _metric("Management changes", None, "Unavailable."),
                *[
                    _metric(item["title"], item.get("publisher") or "News source", source=item.get("url"))
                    for item in stock.get("news", [])
                ],
                _metric("News", None, "No news items are available." if not stock.get("news") else None),
                _metric(
                    "Short interest (% of float)",
                    stock.get("short_percent_float"),
                    "Above 10%, per the course threshold." if high_short else None,
                    "Point-in-time snapshot from Yahoo Finance",
                ),
                _metric("Economic announcements / events", None, "Check an external events calendar."),
            ],
        },
        {
            "id": "price-action",
            "title": "Price action, timing, and potential",
            "items": [
                _metric("Position vs. primary trend", stock["trend"]),
                _metric(
                    f"{stock['indicator_settings']['support_resistance_period']}-session support",
                    stock["support_20d"],
                ),
                _metric(
                    f"{stock['indicator_settings']['support_resistance_period']}-session resistance",
                    stock["resistance_20d"],
                ),
                _metric(
                    "Exponential moving averages (EMA)",
                    None,
                    "Not used for swing trading; the course prefers simple moving averages.",
                ),
                _metric(
                    "VWAP",
                    None,
                    "The course defines VWAP from transaction-level volume, which is not available in daily/weekly candles.",
                ),
                _metric("Prior-session pivot (P)", stock["pivot_levels"]["pivot"]),
                _metric("Prior-session resistance (R1 / R2)", None if stock["pivot_levels"]["r1"] is None or stock["pivot_levels"]["r2"] is None else f'{stock["pivot_levels"]["r1"]} / {stock["pivot_levels"]["r2"]}', "Calculated from the latest completed daily candle."),
                _metric("Prior-session support (S1 / S2)", None if stock["pivot_levels"]["s1"] is None or stock["pivot_levels"]["s2"] is None else f'{stock["pivot_levels"]["s1"]} / {stock["pivot_levels"]["s2"]}', "Calculated from the latest completed daily candle."),
                _metric("Position vs. moving averages", None, "SMA50 and SMA200 are listed in Performance."),
                _metric("Gaps", None, "Verify on the chart; not classified automatically."),
                _metric("Candles / patterns", None, "Visual review of completed candles is required."),
                _metric("Round numbers", None, "Reference levels for manual review only."),
                _metric("Consolidation", None, "Not classified automatically."),
                _metric("Fibonacci", None, "Not calculated until anchor points are specified."),
                _metric("Risk / reward", None, "No automatic entry or exit is provided."),
            ],
        },
        {
            "id": "allocation",
            "title": "Allocation and trade planning (manual)",
            "items": [
                _metric("Size-based score", None, "No arbitrary score; market-cap category is listed above."),
                _metric("Classification score", None, "Enter after your own assessment."),
                _metric("Portfolio allocation (%)", None, "Manual planning field only."),
                _metric("Portfolio adjustments", None, "Manual planning field only."),
                _metric("EPS trend / inflection point", None, "Unavailable."),
                _metric("All-time high / low", None, "Complete history is not guaranteed."),
                _metric("Multiple timeframes", None, "Daily and weekly charts use completed candles only."),
            ],
        },
        {
            "id": "strategy",
            "title": "Trading strategy (manual)",
            "items": [
                _metric("Investment horizon", None, "For personal planning; not a recommendation."),
                _metric("Targets: price / return", None, "For personal planning; not a recommendation."),
                _metric("Entry strategy", None, "For personal planning; not a recommendation."),
            ],
        },
    ]


def matches_screener(stock: dict[str, Any], filters: dict[str, Any]) -> tuple[bool, list[str]]:
    reasons: list[str] = []

    def has_at_least(field: str, minimum: float | None, label: str) -> bool:
        if minimum is None:
            return True
        value = stock.get(field)
        if value is None or value < minimum:
            return False
        reasons.append(f"{label} ≥ {minimum:g}")
        return True

    def has_at_most(field: str, maximum: float | None, label: str) -> bool:
        if maximum is None:
            return True
        value = stock.get(field)
        if value is None or value > maximum:
            return False
        reasons.append(f"{label} ≤ {maximum:g}")
        return True

    price_mode = filters.get("price_mode", "any")
    price = stock.get("price")
    if price_mode != "any":
        if price is None:
            return False, []
        threshold = filters.get("price_threshold", 10)
        if price_mode == "below" and not price < threshold:
            return False, []
        if price_mode == "above" and not price >= threshold:
            return False, []
        reasons.append(f"Price {'<' if price_mode == 'below' else '≥'} ${threshold:g}")

    cap_bucket = filters.get("market_cap_bucket")
    if cap_bucket and stock.get("market_cap_class") != cap_bucket:
        return False, []
    if cap_bucket:
        reasons.append(f"Market cap: {cap_bucket}")

    if not has_at_least(
        "average_volume_3m",
        filters.get("min_average_volume"),
        "Average volume",
    ):
        return False, []
    if not has_at_least(
        "short_percent_float",
        filters.get("min_short_percent"),
        "Short interest %",
    ):
        return False, []
    if not has_at_most("float_shares", filters.get("max_float_shares"), "Float"):
        return False, []
    if not has_at_least(
        "year_range_ratio",
        filters.get("min_year_range_ratio"),
        "52-week range ratio",
    ):
        return False, []

    trend = filters.get("trend")
    if trend and stock.get("trend") != trend:
        return False, []
    if trend:
        reasons.append(f"Trend: {trend}")
    return True, reasons


def complete_weekly_candles(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not history:
        return []
    frame = pd.DataFrame(history)
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame.set_index("date").sort_index()
    weekly = frame.resample("W-FRI", closed="right", label="right").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    today = pd.Timestamp.now(tz="America/New_York").date()
    days_since_friday = (today.weekday() - 4) % 7
    last_friday = today - pd.Timedelta(days=days_since_friday)
    now = pd.Timestamp.now(tz="America/New_York")
    if today.weekday() == 4 and (now.hour < 16 or (now.hour == 16 and now.minute < 15)):
        last_friday -= pd.Timedelta(days=7)
    weekly = weekly.loc[weekly.index.date <= last_friday]
    return _records_from_frame(weekly)


def _records_from_frame(frame: pd.DataFrame) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for timestamp, row in frame.iterrows():
        records.append(
            {
                "date": timestamp.date().isoformat(),
                **{field: _round(float(row[field]), 4) for field in ("open", "high", "low", "close")},
                "volume": int(row["volume"]) if pd.notna(row["volume"]) else None,
            }
        )
    return records
