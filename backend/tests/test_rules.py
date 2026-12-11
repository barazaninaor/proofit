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
        "chart_history_period": 252,
    },
}


def test_analysis_uses_closed_history_and_course_thresholds() -> None:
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
    assert "Below 250,000" in volume_metric["note"]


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


def test_screener_returns_course_criteria_that_matched() -> None:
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
