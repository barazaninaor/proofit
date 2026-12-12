from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import pytest

from backend.app.prospect import build_prospect, cagr
from backend.app.roic import (
    ROICDataUnavailable,
    ROICProvider,
    ROICProviderError,
    ROICTickerNotFound,
)

SETTINGS = {
    "big_five_threshold": 0.10,
    "max_debt_years": 3,
    "minimum_return": 0.15,
    "projection_years": 10,
    "mos_factor": 0.5,
    "pe_factor": 2,
    "roic_long_years": 10,
    "analyst_stale_days": 120,
}


class MemoryCache:
    def __init__(self) -> None:
        self.payloads: dict[str, Any] = {}

    def get(self, key: str) -> Any | None:
        return self.payloads.get(key)

    def set(self, key: str, payload: Any, ttl_seconds: int) -> None:
        self.payloads[key] = payload

    def save_short_snapshot(
        self,
        symbol: str,
        week: str,
        short_percent_float: float | None,
        shares_short: float | None,
        captured_at: str,
    ) -> None:
        raise NotImplementedError

    def get_universe_sync(self, universe: str) -> str | None:
        raise NotImplementedError

    def sync_sp500_stocks(
        self, stocks: list[tuple[str, str, str]], synced_at: str
    ) -> None:
        raise NotImplementedError

    def get_sp500_stocks(self) -> list[dict[str, str]]:
        raise NotImplementedError


def sample_data() -> dict[str, Any]:
    years = range(2015, 2026)
    income = []
    balance = []
    cash_flow = []
    per_share = []
    profitability = []
    multiples = []
    for index, year in enumerate(years):
        income.append(
            {
                "period_type": "annual",
                "fiscal_year": year,
                "currency": "USD",
                "is_sales_revenue_turnover": 100 * 1.12**index,
                "is_gross_profit": 50 * 1.12**index,
                "is_oper_income": 25 * 1.12**index,
                "is_net_income": 15 * 1.12**index,
                "diluted_eps": 1 + index * 0.1,
                "eps": 1 + index * 0.1,
                "is_avg_num_sh_for_eps": 10,
                "is_sh_for_diluted_eps": 10,
            }
        )
        balance.append(
            {
                "period_type": "annual",
                "fiscal_year": year,
                "currency": "USD",
                "bs_eqty_bef_minority_int_detailed": 100 * 1.1**index,
                "bs_sh_out": 10,
                "bs_lt_borrow": 2 * 10 * 1.11**index,
                "bs_tot_asset": 200,
            }
        )
        cash_flow.append(
            {
                "period_type": "annual",
                "fiscal_year": year,
                "currency": "USD",
                "cf_free_cash_flow": 10 * 1.11**index,
            }
        )
        per_share.append(
            {
                "period_type": "annual",
                "fiscal_year": year,
                "currency": "USD",
                "book_val_per_sh": 10 * 1.1**index,
            }
        )
        profitability.append(
            {
                "period_type": "annual",
                "fiscal_year": year,
                "currency": "USD",
                "return_on_inv_capital": 15,
            }
        )
        multiples.append(
            {
                "period_type": "annual",
                "fiscal_year": year,
                "currency": "USD",
                "average_price_earnings_ratio": 20,
            }
        )
    return {
        "ticker": {
            "symbol": "TEST",
            "name": "Test Company",
            "exchange": "NASDAQ",
            "identifier": "NASDAQ:TEST",
        },
        "annual": {
            "income": income,
            "balance": balance,
            "cash_flow": cash_flow,
            "per_share": per_share,
            "profitability": profitability,
            "multiples": multiples,
        },
        "ttm": {"period_type": "ttm", "diluted_eps": 5},
        "price": {"close": 100, "currency": "USD"},
    }


def test_build_prospect_uses_annual_fiscal_years_and_calculates_sticker() -> None:
    report = build_prospect(
        sample_data(),
        SETTINGS,
        g_analyst=0.08,
        g_analyst_date=date(2026, 1, 1),
    )

    assert report["points"] == 11
    assert report["basis"] == "10Y"
    assert report["window_periods"] == 10
    assert report["inputs"]["g_hist"] == pytest.approx(0.1)
    assert report["inputs"]["g"] == pytest.approx(0.08)
    assert report["inputs"]["historical_pe"] == pytest.approx(20)
    expected_sticker = 5 * 1.08**10 * 16 / 1.15**10
    assert report["sticker"] == pytest.approx(expected_sticker)
    assert report["debt"]["years_to_repay"] == pytest.approx(2)
    assert report["big_five"]["roic"]["avg_long"] == pytest.approx(0.15)
    assert report["history"][0]["year"] == 2015
    assert report["statements"]["income"]["periods"] == list(range(2015, 2026))
    assert "no_analyst" not in report["flags"]


def test_missing_or_non_positive_growth_endpoints_are_unavailable() -> None:
    assert cagr(0, 10, 5) is None
    assert cagr(-2, 10, 5) is None
    assert cagr(10, -1, 5) is None
    assert cagr(10, 20, 0) is None


def test_latest_incomplete_fiscal_year_does_not_count_toward_history() -> None:
    data = sample_data()
    data["annual"]["cash_flow"] = [
        row for row in data["annual"]["cash_flow"] if row["fiscal_year"] != 2025
    ]

    report = build_prospect(data, SETTINGS)

    assert report["points"] == 0
    assert report["basis"] == "insufficient"
    assert report["sticker"] is None
    assert report["history"][-1]["fcf"] is None


def test_five_year_fallback_and_stale_manual_estimate_flags() -> None:
    data = sample_data()
    for rows in data["annual"].values():
        rows[:] = [row for row in rows if row["fiscal_year"] >= 2021]

    report = build_prospect(
        data,
        SETTINGS,
        g_analyst=0.08,
        g_analyst_date=date.today() - timedelta(days=121),
    )

    assert report["points"] == 5
    assert report["basis"] == "5Y"
    assert report["window_periods"] == 4
    assert "short_window" in report["flags"]
    assert "analyst_stale" in report["flags"]


def test_non_positive_ttm_eps_disables_sticker_price() -> None:
    data = sample_data()
    data["ttm"]["diluted_eps"] = -1

    report = build_prospect(data, SETTINGS)

    assert report["sticker"] is None
    assert report["reason"] == "eps_unavailable_or_non_positive"


def test_currency_mismatch_hides_price_status() -> None:
    data = sample_data()
    data["price"]["currency"] = "EUR"

    report = build_prospect(data, SETTINGS)

    assert report["status"] == "unavailable_currency_mismatch"
    assert "currency_mismatch" in report["flags"]


def _html_table(headers: list[str], rows: list[list[str]]) -> str:
    header_html = "".join(f"<th>{cell}</th>" for cell in headers)
    rows_html = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return f"<table><tr>{header_html}</tr>{rows_html}</table>"


def _roic_pages() -> tuple[str, str]:
    years = list(range(2015, 2026))
    overview_headers = ["Customize view", "USD"] + [
        f"{year} Y" for year in years
    ] + ["TTM"]
    overview_rows = [
        ["Revenue per Share", ""] + [str(10 + index) for index in range(11)] + [""],
        ["Book Value per Share", ""]
        + [str(10 * 1.1**index) for index in range(11)]
        + [""],
        ["Return on Invested Capital (%)", ""]
        + ["15"] * 11
        + [""],
        ["Basic EPS, GAAP", ""]
        + [str(1 + index * 0.1) for index in range(11)]
        + ["5"],
        ["Diluted EPS, GAAP", ""]
        + [str(1 + index * 0.1) for index in range(11)]
        + ["5"],
        ["Average Price/Earnings Ratio", ""]
        + ["20"] * 11
        + [""],
    ]
    quote_page = (
        "<html><body><h1>Test Company</h1><span>NASDAQ:TEST</span>"
        '<div><span data-cy="company_header_price">100.00</span>'
        "<span>USD</span></div>"
        + _html_table(overview_headers, overview_rows)
        + "</body></html>"
    )

    statement_headers = ["Customize view"] + [f"{year} Y" for year in years]

    def statement(rows: list[tuple[str, list[str]]]) -> str:
        return _html_table(
            statement_headers,
            [[label] + values for label, values in rows],
        )

    revenue = [str(100 * 1.12**index) for index in range(11)]
    eps = [str(1 + index * 0.1) for index in range(11)]
    income = statement(
        [
            ("Sales/Revenue/Turnover", revenue),
            ("Gross Profit", [str(50 * 1.12**i) for i in range(11)]),
            ("Operating Income (Loss)", [str(25 * 1.12**i) for i in range(11)]),
            ("Net Income, GAAP", [str(15 * 1.12**i) for i in range(11)]),
            ("Basic EPS, GAAP", eps),
            ("Diluted EPS, GAAP", eps),
            ("Basic Weighted Avg Shares", ["10"] * 11),
            ("Diluted Weighted Avg Shares", ["10"] * 11),
        ]
    )
    balance = statement(
        [
            ("Total Assets", ["200"] * 11),
            ("Equity Before Minority Interest", [str(100 * 1.1**i) for i in range(11)]),
            ("Total Equity", [str(100 * 1.1**i) for i in range(11)]),
            ("LT Debt", [str(20 * 1.11**i) for i in range(11)]),
            ("Shares Outstanding", ["10"] * 11),
        ]
    )
    cash_flow = statement(
        [
            ("Cash from Operating Activities", ["15"] * 11),
            ("Free Cash Flow", [str(10 * 1.11**i) for i in range(11)]),
        ]
    )
    financials_page = (
        "<html><body><div>Currency: USD</div>"
        "<h2>Income Statement</h2>"
        + income
        + "<h2>Balance Sheet</h2>"
        + balance
        + "<h2>Cash Flow Statement</h2>"
        + cash_flow
        + "</body></html>"
    )
    return quote_page, financials_page


def test_roic_provider_scrapes_eleven_years_and_caches_the_result() -> None:
    quote_page, financials_page = _roic_pages()
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        page = financials_page if request.url.path.endswith("/financials") else quote_page
        return httpx.Response(200, text=page, request=request)

    provider = ROICProvider(
        MemoryCache(),
        86400,
        httpx.Client(transport=httpx.MockTransport(handle)),
    )
    try:
        first = provider.get_prospect_data("TEST")
        second = provider.get_prospect_data("TEST")
        report = build_prospect(first, SETTINGS)
    finally:
        provider.close()

    assert first == second
    assert first["ticker"]["identifier"] == "NASDAQ:TEST"
    assert first["price"] == {"close": 100, "currency": "USD"}
    assert len(first["annual"]["income"]) == 11
    assert first["annual"]["income"][0]["fiscal_year"] == 2015
    assert first["annual"]["income"][-1]["fiscal_year"] == 2025
    assert first["ttm"]["diluted_eps"] == 5
    assert report["points"] == 11
    assert report["basis"] == "10Y"
    assert report["statements"]["income"]["periods"] == list(range(2015, 2026))
    assert len(calls) == 2
    assert all("/api/" not in path for path in calls)


def test_roic_provider_surfaces_a_public_page_403_without_retrying() -> None:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(403, request=request)

    provider = ROICProvider(
        MemoryCache(),
        86400,
        httpx.Client(transport=httpx.MockTransport(handle)),
    )
    try:
        with pytest.raises(ROICProviderError, match="HTTP 403"):
            provider.get_prospect_data("TEST")
    finally:
        provider.close()

    assert calls == ["/quote/TEST"]


def test_roic_provider_rejects_invalid_tickers_and_missing_statement_tables() -> None:
    provider = ROICProvider(
        MemoryCache(),
        86400,
        httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200,
                    text="<html><body><h1>Test Company</h1></body></html>",
                    request=request,
                )
            )
        ),
    )
    try:
        with pytest.raises(ROICTickerNotFound):
            provider.get_prospect_data("TEST/OTHER")
        with pytest.raises(ROICDataUnavailable, match="per-share history"):
            provider.get_prospect_data("TEST")
    finally:
        provider.close()
