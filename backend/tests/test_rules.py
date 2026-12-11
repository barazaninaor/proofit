from __future__ import annotations

from backend.app.rules import analyze_stock, matches_screener

CONFIG = {
    "criteria": {
        "price_below_usd": 10,
        "average_volume_3m_min": 250_000,
        "short_percent_float_watch": 10,
        "float_shares_watch": 50_000_000,
        "float_shares_high_risk": 10_000_000,
        "year_range_ratio_watch": 2,
        "market_cap": {
            "mega_min": 100_000_000_000,
            "large_min": 10_000_000_000,
            "medium_min": 2_000_000_000,
            "small_min": 250_000_000,
        },
    },
    "indicators": {
        "moving_average_periods": [50, 200],
        "trend_short_period": 50,
        "trend_long_period": 200,
        "atr_period": 14,
        "support_resistance_period": 20,
        "average_volume_period": 63,
        "fibonacci_retracement_levels": [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1],
    },
    "analysis": {
        "correlation_minimum_sessions": 3,
        "earnings_reaction_count": 4,
    },
    "market_benchmarks": {
        "market": "SPY",
        "industries": {"Semiconductors": "SMH"},
        "sectors": {"Technology": "XLK"},
    },
    "portfolio_risk": {
        "maximum_sector_allocation_percent": 30,
        "maximum_index_etf_allocation_percent": 100,
        "index_etfs": ["SPY", "QQQ", "DIA"],
    },
}


def test_analysis_uses_closed_history_and_configured_thresholds() -> None:
    history = [
        {
            "date": f"2025-01-{day:02d}",
            "open": 8.0,
            "high": 12.0,
            "low": 8.0,
            "close": 10.0,
            "volume": 200_000,
        }
        for day in range(1, 21)
    ]
    history[-1]["close"] = 9.0
    stock = {
        "symbol": "TEST",
        "history": history,
        "market_cap": 1_000_000_000,
        "float_shares": 40_000_000,
        "short_percent_float": 12.0,
        "52_week_high": 12.0,
        "52_week_low": 6.0,
        "warnings": [],
        "news": [],
    }

    result = analyze_stock(stock, CONFIG)

    assert result["price"] == 9.0
    assert result["average_volume_3m"] == 200_000
    assert result["year_range_ratio"] == 2.0
    assert result["market_cap_class"] == "Small Cap"
    assert result["atr14"] == 0.29
    assert result["support_20d"] == 8.0
    assert result["resistance_20d"] == 12.0
    assert result["pivot_levels"] == {
        "pivot": 9.67,
        "r1": 11.33,
        "r2": 13.67,
        "s1": 7.33,
        "s2": 5.67,
    }
    identity = next(section for section in result["analysis_sections"] if section["id"] == "identity")
    volume_metric = next(item for item in identity["items"] if item["label"] == "3-month average volume")
    assert "250,000" in volume_metric["note"]
    assert "threshold" in volume_metric["note"]
    assert [section["id"] for section in result["analysis_sections"]] == [
        "identity",
        "performance",
        "price-action",
        "allocation",
    ]
    allocation = result["analysis_sections"][-1]
    assert allocation["title"] == "Risk management"
    assert len(allocation["items"]) == 1
    assert allocation["items"][0]["value"] == 30
    index_fund_result = analyze_stock({**stock, "symbol": "SPY"}, CONFIG)
    index_allocation = index_fund_result["analysis_sections"][-1]["items"][0]
    assert index_allocation["value"] == 100
    assert not any(
        "VWAP" in item["label"]
        for section in result["analysis_sections"]
        for item in section["items"]
    )


def test_analysis_calculates_correlations_fundamentals_and_earnings_reactions() -> None:
    dates = ["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07"]
    closes = [100.0, 110.0, 99.0, 108.0]
    adjusted_closes = [100.0, 102.0, 98.0, 105.0]
    history = [
        {
            "date": date,
            "open": close,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "adj_close": adjusted_close,
            "volume": 1_000,
        }
        for date, close, adjusted_close in zip(dates, closes, adjusted_closes)
    ]
    benchmark_history = [
        {"date": date, "close": adjusted_close * 2}
        for date, adjusted_close in zip(dates, adjusted_closes)
    ]
    stock = {
        "symbol": "TEST",
        "sector": "Technology",
        "industry": "Semiconductors",
        "history": history,
        "benchmark_histories": {
            "SPY": benchmark_history,
            "SMH": benchmark_history,
        },
        "quarterly_financials": [
            {"period": "2025-03-31", "revenue": 125, "net_income": 20},
            {"period": "2024-03-31", "revenue": 100, "net_income": 10},
        ],
        "earnings_dates": [
            {"date": "2025-01-02T16:00:00-05:00", "reported_eps": 1.2},
            {"date": "2025-01-06T08:00:00-05:00", "reported_eps": 1.4},
        ],
        "warnings": [],
        "news": [],
    }

    result = analyze_stock(stock, CONFIG)

    assert result["market_correlation"] == 1.0
    assert result["sector_correlation"] == 1.0
    assert result["sector_benchmark"] == "SMH"
    assert result["revenue_growth_yoy"] == 25.0
    assert result["earnings_growth_yoy"] == 100.0
    assert [item["change_percent"] for item in result["earnings_reactions"]] == [
        -10.0,
        10.0,
    ]
    assert result["average_earnings_reaction"] == 0.0


def test_atr_and_price_levels_are_unavailable_when_required_candles_are_missing() -> None:
    history = [
        {
            "date": f"2025-01-{day:02d}",
            "open": 8.0,
            "high": 12.0,
            "low": 8.0,
            "close": 10.0,
            "volume": 200_000,
        }
        for day in range(1, 21)
    ]
    history[-1]["high"] = None
    stock = {
        "symbol": "TEST",
        "history": history,
        "warnings": [],
        "news": [],
    }

    result = analyze_stock(stock, CONFIG)

    assert result["atr14"] is None
    assert result["support_20d"] is None
    assert result["resistance_20d"] is None
    assert result["pivot_levels"]["pivot"] is None


def test_analysis_preserves_all_available_history_for_charting() -> None:
    history = [
        {
            "date": f"bar-{index}",
            "open": 10 + index / 10,
            "high": 11 + index / 10,
            "low": 9 + index / 10,
            "close": 10 + index / 10,
            "volume": 500_000,
        }
        for index in range(400)
    ]
    stock = {"symbol": "LONG", "history": history, "warnings": [], "news": []}

    result = analyze_stock(stock, CONFIG)

    assert result["history"] == history
    assert len(result["history"]) == 400


def test_relative_volume_compares_latest_session_with_prior_average() -> None:
    history = [
        {
            "date": f"bar-{index}",
            "open": 10.0,
            "high": 11.0,
            "low": 9.0,
            "close": 10.0,
            "volume": 1_000,
        }
        for index in range(64)
    ]
    history[-1]["volume"] = 2_000
    result = analyze_stock(
        {"symbol": "VOLUME", "history": history, "warnings": [], "news": []},
        CONFIG,
    )

    assert result["relative_volume"] == 2.0


def test_screener_rejects_missing_values_when_filter_requires_them() -> None:
    stock = {
        "price": 25.0,
        "market_cap_class": "Large Cap",
        "average_volume_3m": None,
        "short_percent_float": 12.0,
        "float_shares": 20_000_000,
        "year_range_ratio": 2.5,
        "trend": "Rising",
    }
    filters = {
        "price_mode": "above",
        "price_threshold": 10,
        "market_cap_bucket": None,
        "min_average_volume": 250_000,
        "min_short_percent": None,
        "max_float_shares": 30_000_000,
        "min_year_range_ratio": 2,
        "trend": None,
    }

    matches, reasons = matches_screener(stock, filters)

    assert not matches
    assert reasons == []


def test_screener_returns_matching_criteria() -> None:
    stock = {
        "price": 8.0,
        "market_cap_class": "Small Cap",
        "average_volume_3m": 300_000,
        "short_percent_float": 12.5,
        "float_shares": 9_000_000,
        "year_range_ratio": 2.2,
        "trend": "Rising",
    }
    filters = {
        "price_mode": "below",
        "price_threshold": 10,
        "market_cap_bucket": "Small Cap",
        "min_average_volume": 250_000,
        "min_short_percent": 10,
        "max_float_shares": 10_000_000,
        "min_year_range_ratio": 2,
        "trend": "Rising",
    }

    matches, reasons = matches_screener(stock, filters)

    assert matches
    assert len(reasons) == 7
