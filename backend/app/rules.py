from __future__ import annotations

import math
from datetime import date
from typing import Any

import pandas as pd


def _round(value: float | None, digits: int = 2) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, digits)


def _finite_number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _performance(closes: list[float], sessions: int) -> float | None:
    if len(closes) <= sessions or closes[-sessions - 1] == 0:
        return None
    return _round((closes[-1] / closes[-sessions - 1] - 1) * 100)


def _daily_returns(history: list[dict[str, Any]]) -> dict[str, float]:
    closes: dict[str, float] = {}
    for row in history:
        raw_close = row.get("adj_close")
        close = _finite_number(raw_close if raw_close is not None else row.get("close"))
        if close is None or close <= 0:
            continue
        try:
            session_date = pd.Timestamp(row["date"]).date().isoformat()
            closes[session_date] = close
        except (KeyError, TypeError, ValueError):
            continue
    ordered = sorted(closes.items())
    returns: dict[str, float] = {}
    for index in range(1, len(ordered)):
        previous_date, previous_close = ordered[index - 1]
        current_date, current_close = ordered[index]
        if (
            previous_close > 0
            and (pd.Timestamp(current_date) - pd.Timestamp(previous_date)).days <= 4
        ):
            returns[current_date] = current_close / previous_close - 1
    return returns


def _correlation(
    stock_history: list[dict[str, Any]],
    benchmark_history: list[dict[str, Any]],
    minimum_sessions: int,
) -> tuple[float | None, int]:
    stock_returns = _daily_returns(stock_history)
    benchmark_returns = _daily_returns(benchmark_history)
    dates = sorted(stock_returns.keys() & benchmark_returns.keys())
    if len(dates) < minimum_sessions:
        return None, len(dates)
    correlation = pd.Series(
        [stock_returns[date] for date in dates], dtype="float64"
    ).corr(pd.Series([benchmark_returns[date] for date in dates], dtype="float64"))
    if pd.isna(correlation):
        return None, len(dates)
    return _round(float(correlation), 3), len(dates)


def peer_comparison(
    history: list[dict[str, Any]],
    peer_histories: dict[str, list[dict[str, Any]]],
    minimum_sessions: int,
) -> dict[str, float | None]:
    """Correlation and quarterly performance of the middle competitor."""
    correlations, quarters = [], []
    for peer_history in peer_histories.values():
        value, _sessions = _correlation(history, peer_history, minimum_sessions)
        if value is not None:
            correlations.append(value)
        quarter = _performance([row["close"] for row in peer_history if row.get("close")], 63)
        if quarter is not None:
            quarters.append(quarter)
    return {
        "median_correlation": _round(float(pd.Series(correlations).median())) if correlations else None,
        "median_quarter_percent": _round(float(pd.Series(quarters).median())) if quarters else None,
    }


def _year_over_year_growth(
    financials: list[dict[str, Any]], field: str
) -> tuple[float | None, str | None, str | None]:
    available = [
        item
        for item in financials
        if item.get("period") and item.get(field) is not None
    ]
    if not available:
        return None, None, None
    latest = max(available, key=lambda item: item["period"])
    latest_date = pd.Timestamp(latest["period"])
    target_date = latest_date - pd.DateOffset(years=1)
    prior_candidates = [
        item
        for item in available
        if item is not latest
        and abs((pd.Timestamp(item["period"]) - target_date).days) <= 45
    ]
    if not prior_candidates:
        return None, latest["period"], None
    prior = min(
        prior_candidates,
        key=lambda item: abs((pd.Timestamp(item["period"]) - target_date).days),
    )
    prior_value = float(prior[field])
    latest_value = float(latest[field])
    if prior_value <= 0:
        return None, latest["period"], prior["period"]
    return (
        _round((latest_value / prior_value - 1) * 100),
        latest["period"],
        prior["period"],
    )


def _earnings_reactions(
    history: list[dict[str, Any]],
    announcements: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    candles: list[tuple[date, float]] = []
    for row in history:
        close = _finite_number(row.get("close"))
        if not row.get("date") or close is None or close <= 0:
            continue
        try:
            candles.append((pd.Timestamp(row["date"]).date(), close))
        except (TypeError, ValueError):
            continue
    candles.sort(key=lambda item: item[0])
    reactions: list[dict[str, Any]] = []
    for announcement in sorted(
        announcements, key=lambda item: str(item.get("date") or ""), reverse=True
    ):
        try:
            timestamp = pd.Timestamp(announcement["date"])
            announcement_date = timestamp.date()
        except (KeyError, TypeError, ValueError):
            continue
        after_close = timestamp.hour >= 16
        target_index = next(
            (
                index
                for index, (session_date, _close) in enumerate(candles)
                if session_date > announcement_date
            ),
            None,
        ) if after_close else next(
            (
                index
                for index, (session_date, _close) in enumerate(candles)
                if session_date >= announcement_date
            ),
            None,
        )
        if target_index is None or target_index == 0:
            continue
        previous_close = candles[target_index - 1][1]
        reaction_close = candles[target_index][1]
        if previous_close <= 0:
            continue
        change_percent = _round((reaction_close / previous_close - 1) * 100)
        if change_percent is None:
            continue
        reactions.append(
            {
                "date": announcement_date.isoformat(),
                "change_percent": change_percent,
                "reported_eps": announcement.get("reported_eps"),
            }
        )
        if len(reactions) >= limit:
            break
    return reactions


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
    prior_volumes = [
        float(row["volume"])
        for row in history[-(volume_period + 1):-1]
        if row.get("volume") is not None and row["volume"] >= 0
    ]
    prior_average_volume = (
        sum(prior_volumes) / volume_period
        if len(prior_volumes) == volume_period
        else None
    )
    relative_volume = (
        _round(latest_volume / prior_average_volume, 2)
        if latest_volume is not None and prior_average_volume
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
    analysis_settings = config.get("analysis", {})
    benchmark_settings = config.get("market_benchmarks", {})
    industry_benchmarks = benchmark_settings.get("industries", {})
    sector_benchmarks = benchmark_settings.get("sectors", {})
    sector_benchmark = (
        industry_benchmarks.get(stock.get("industry"))
        or sector_benchmarks.get(stock.get("sector"))
    )
    minimum_correlation_sessions = int(
        analysis_settings.get("correlation_minimum_sessions", 60)
    )
    benchmark_histories = stock.get("benchmark_histories") or {}
    market_benchmark = benchmark_settings.get("market", "SPY")
    market_history = benchmark_histories.get(market_benchmark, [])
    market_correlation, market_overlap = (
        _correlation(history, market_history, minimum_correlation_sessions)
        if market_history
        else (None, 0)
    )
    sector_history = benchmark_histories.get(sector_benchmark, []) if sector_benchmark else []
    sector_correlation, sector_overlap = (
        _correlation(history, sector_history, minimum_correlation_sessions)
        if sector_history
        else (None, 0)
    )
    quarterly_financials = stock.get("quarterly_financials") or []
    revenue_growth, revenue_period, revenue_comparison_period = _year_over_year_growth(
        quarterly_financials, "revenue"
    )
    earnings_growth, earnings_period, earnings_comparison_period = _year_over_year_growth(
        quarterly_financials, "net_income"
    )
    earnings_reactions = _earnings_reactions(
        history,
        stock.get("earnings_dates") or [],
        int(analysis_settings.get("earnings_reaction_count", 4)),
    )
    average_earnings_reaction = (
        _round(
            sum(float(item["change_percent"]) for item in earnings_reactions)
            / len(earnings_reactions)
        )
        if earnings_reactions
        else None
    )
    allocation_settings = config.get("portfolio_risk", {})
    index_etfs = {
        str(symbol).upper()
        for symbol in allocation_settings.get("index_etfs", [])
    }
    is_index_etf = str(stock.get("symbol", "")).upper() in index_etfs
    maximum_allocation = allocation_settings.get(
        "maximum_index_etf_allocation_percent" if is_index_etf
        else "maximum_sector_allocation_percent"
    )
    allocation_note = (
        "Broad index ETFs listed in the rules are exempt from the sector cap."
        if is_index_etf
        else (
            "Maximum total exposure to this sector/ETF. Existing holdings in the same sector use part of this cap; current portfolio exposure is not available."
        )
    )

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
        "market_correlation": market_correlation,
        "market_correlation_sessions": market_overlap,
        "market_benchmark": market_benchmark,
        "sector_correlation": sector_correlation,
        "sector_correlation_sessions": sector_overlap,
        "sector_benchmark": sector_benchmark,
        "revenue_growth_yoy": revenue_growth,
        "revenue_growth_period": revenue_period,
        "revenue_comparison_period": revenue_comparison_period,
        "earnings_growth_yoy": earnings_growth,
        "earnings_growth_period": earnings_period,
        "earnings_comparison_period": earnings_comparison_period,
        "earnings_reactions": earnings_reactions,
        "average_earnings_reaction": average_earnings_reaction,
        "maximum_portfolio_allocation_percent": maximum_allocation,
        "maximum_portfolio_allocation_note": allocation_note,
        "sma50": sma50,
        "sma200": sma200,
        "trend": trend,
        "atr14": atr14,
        "support_20d": support_20d,
        "resistance_20d": resistance_20d,
        "pivot_levels": pivot_levels,
        "indicator_settings": indicator_settings,
        "market_cap_class": _market_cap_class(stock.get("market_cap"), criteria),
        "history": history,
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
        "market_correlation",
        "sector_correlation",
        "revenue_growth_yoy",
        "earnings_growth_yoy",
        "average_earnings_reaction",
    ):
        enriched.setdefault(field, None if field != "news" else [])
    enriched["analysis_sections"] = _analysis_sections(
        enriched, criteria, analysis_settings
    )
    return enriched


def _metric(
    label: str, value: Any, note: str | None = None, source: str | None = None
) -> dict[str, Any]:
    return {"label": label, "value": value, "note": note, "source": source}


def _analysis_sections(
    stock: dict[str, Any],
    criteria: dict[str, Any],
    analysis_settings: dict[str, Any],
) -> list[dict[str, Any]]:
    performances = stock["performance"]
    low_float = (
        stock["float_shares"] is not None
        and stock["float_shares"] < criteria["float_shares_watch"]
    )
    low_volume = (
        stock["average_volume_3m"] is not None
        and stock["average_volume_3m"] < criteria["average_volume_3m_min"]
    )
    price_note = (
        "Below the screening threshold; requires special consideration."
        if stock["price"] is not None
        and stock["price"] < criteria["price_below_usd"]
        else None
    )
    correlation_minimum = int(
        analysis_settings.get("correlation_minimum_sessions", 60)
    )
    market_correlation_note = (
        f"Pearson correlation of daily returns over {stock['market_correlation_sessions']} overlapping sessions."
        if stock["market_correlation"] is not None
        else f"Unavailable; at least {correlation_minimum} overlapping completed sessions are required."
    )
    sector_correlation_note = (
        f"Pearson correlation of daily returns over {stock['sector_correlation_sessions']} overlapping sessions."
        if stock["sector_correlation"] is not None
        else (
            f"Unavailable; at least {correlation_minimum} overlapping completed sessions are required."
            if stock.get("sector_benchmark")
            else "No industry or sector ETF is configured for this classification."
        )
    )
    revenue_note = (
        f"Latest quarter {stock['revenue_growth_period']} vs. {stock['revenue_comparison_period']}."
        if stock.get("revenue_growth_period") and stock.get("revenue_comparison_period")
        else "Yahoo Finance does not have matching quarterly revenue data from a year earlier."
    )
    earnings_note = (
        f"Latest quarter {stock['earnings_growth_period']} vs. {stock['earnings_comparison_period']}."
        if stock.get("earnings_growth_period") and stock.get("earnings_comparison_period")
        else "Yahoo Finance does not have matching positive prior-year net income data."
    )
    earnings_reaction_metrics = [
        _metric(
            f"Earnings reaction {item['date']} (%)",
            item["change_percent"],
            "Close-to-close change from the prior session to the first session after the announcement.",
            "Yahoo Finance earnings dates and completed daily prices",
        )
        for item in stock.get("earnings_reactions", [])
    ]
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
                    "Below the configured threshold of 50 million shares." if low_float else None,
                ),
                _metric("Latest daily volume", stock["volume"]),
                _metric(
                    "3-month average volume",
                    stock["average_volume_3m"],
                    "Below the configured threshold of 250,000 shares." if low_volume else None,
                ),
                _metric("Relative volume", stock["relative_volume"], "Latest volume / 3-month average"),
                _metric("52-week range (high / low)", stock["year_range_ratio"]),
                _metric(
                    f"ATR {stock['indicator_settings']['atr_period']} (volatility measure)",
                    stock["atr14"],
                    f"(Highest high − lowest low over {stock['indicator_settings']['atr_period']} sessions) ÷ {stock['indicator_settings']['atr_period']}",
                ),
                _metric("Beta", stock.get("beta")),
                _metric("Sector", stock.get("sector")),
                _metric("Industry", stock.get("industry")),
                _metric("Chart direction", stock["trend"], "Trend compares price with SMA50 and SMA50 with SMA200."),
                *[
                    _metric(
                        item["title"],
                        item.get("publisher") or "News source",
                        source=item.get("url"),
                    )
                    for item in stock.get("news", [])
                ],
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
                _metric(
                    f"Market correlation ({stock.get('market_benchmark') or 'SPY'})",
                    stock["market_correlation"],
                    market_correlation_note,
                    "Pearson correlation of daily returns",
                ),
                _metric(
                    f"Sector ETF correlation ({stock.get('sector_benchmark') or 'N/A'})",
                    stock["sector_correlation"],
                    sector_correlation_note,
                    "Pearson correlation of daily returns",
                ),
                _metric(
                    "Revenue growth YoY (%)",
                    stock["revenue_growth_yoy"],
                    revenue_note,
                    "Yahoo Finance quarterly income statement",
                ),
                _metric(
                    "Net income growth YoY (%)",
                    stock["earnings_growth_yoy"],
                    earnings_note,
                    "Yahoo Finance quarterly income statement",
                ),
                _metric(
                    "Average earnings reaction (%)",
                    stock["average_earnings_reaction"],
                    (
                        f"Average of {len(stock['earnings_reactions'])} available announcement reactions."
                        if stock.get("earnings_reactions")
                        else "Historical announcement dates or completed daily prices are unavailable."
                    ),
                    "Yahoo Finance earnings dates and completed daily prices",
                ),
                *earnings_reaction_metrics,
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
                    "Simple moving averages are used instead for swing analysis.",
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
            "title": "Risk management",
            "items": [
                _metric(
                    "Max Portfolio Allocation (%)",
                    stock["maximum_portfolio_allocation_percent"],
                    stock["maximum_portfolio_allocation_note"],
                ),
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
