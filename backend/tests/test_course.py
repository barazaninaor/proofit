from __future__ import annotations

import json
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

import pandas as pd
import pytest
import yaml
from yfinance.exceptions import YFRateLimitError

from backend.app import technicals as ta
from backend.app.cache import SQLiteCache
from backend.app.course_card import build_course_card
from backend.app.finviz import company_facts, parse_finviz_profile, parse_finviz_snapshot
from backend.app.fmp import FMPProvider
from backend.app.identity import classify, identity, position_limit, is_leveraged_fund
from backend.app.market_data import MarketDataSource
from backend.app.provider import DataProviderError, YFinanceProvider, _profile_fields
from backend.app.rules import analyze_stock, complete_weekly_candles
from backend.app.scanner import DailyScanner, candidate_priority, ideas_response
from backend.app.setups import SCREENS, detect_setups

CONFIG = yaml.safe_load((Path(__file__).parents[1] / "config" / "rules.yaml").read_text(encoding="utf-8"))
LAST = date(2026, 12, 24)


def candles(closes: list[float], volume: float = 1_000_000) -> list[dict[str, Any]]:
    days: list[date] = []
    day = LAST
    while len(days) < len(closes):
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    rows = []
    for index, (when, close) in enumerate(zip(reversed(days), closes)):
        opened = closes[index - 1] if index else close
        rows.append({
            "date": when.isoformat(), "open": opened, "close": close, "volume": volume,
            "high": max(opened, close) * 1.01, "low": min(opened, close) * 0.99, "adj_close": close,
        })
    return rows


def rising(count: int = 400, start: float = 50, step: float = 0.1) -> list[float]:
    return [start + step * i + (1 if i % 10 < 5 else 0) for i in range(count)]


def found(rows: list[dict[str, Any]], **facts: Any) -> dict[str, dict[str, Any]]:
    return {setup["id"]: setup for setup in detect_setups(ta.bars_from_history(rows), {"name": "Test Inc", "splits": [], **facts}, CONFIG)}


def flat_then(last: list[dict[str, float]]) -> list[dict[str, Any]]:
    rows = candles([100 + (i % 4) * 0.5 for i in range(400)] + [100.0] * len(last))
    for row, change in zip(rows[-len(last):], last):
        row.update(change)
    return rows


def test_breakout_needs_a_close_above_the_high_and_volume() -> None:
    strong = {"open": 101, "high": 108, "low": 100.5, "close": 107, "volume": 3_000_000}
    match = found(flat_then([strong]))["breakout"]
    assert match["sessions_ago"] == 0 and match["score"] >= 2
    assert "breakout" not in found(flat_then([strong | {"volume": 1_000_000}]))
    # A wick above the high that closes back inside is not a real breakout.
    assert "breakout" not in found(flat_then([strong | {"close": 101.2}]))


def test_open_gap_is_found_and_a_filled_gap_is_not() -> None:
    gap = {"open": 108, "high": 113, "low": 107, "close": 112.5, "volume": 4_000_000}
    match = found(flat_then([gap]))["gap"]
    assert "Breaks the 52-week high" in [f["label"] for f in match["factors"] if f["met"]]
    assert "gap" not in found(flat_then([gap, {"open": 110, "high": 110, "low": 95, "close": 96, "volume": 4_000_000}]))


def test_small_gap_is_not_interesting() -> None:
    bars = ta.bars_from_history(flat_then([{"open": 102, "high": 103, "low": 101.6, "close": 102.5}]))
    assert ta.find_gaps(bars, CONFIG["technicals"], 63) == []


def test_flag_skips_a_price_that_does_not_move() -> None:
    closes = [50 + 0.02 * i for i in range(340)] + [57 + i for i in range(20)]
    closes += [76 - (i % 3) * 0.8 for i in range(20)]
    assert "flag" in found(candles(closes))
    pinned = candles(closes)
    for row in pinned[-21:]:
        row.update(open=76.0, high=76.1, low=75.9, close=76.0)
    assert "flag" not in found(pinned)


def test_short_screens_need_known_short_interest() -> None:
    rows = candles(rising())
    assert "squeeze" not in found(rows, short_percent_float=None)
    assert "squeeze" not in found(rows, short_percent_float=9.9)
    match = found(rows, short_percent_float=25, days_to_cover=None)["squeeze"]
    assert match["factors"][1]["met"] is None


def test_reverse_split_and_new_listing() -> None:
    rows = candles(rising(80))
    splits = [{"date": (LAST - timedelta(days=10)).isoformat(), "ratio": 0.05}]
    matches = found(rows, splits=splits, first_trade_date=rows[0]["date"])
    assert matches["reverse-split"]["headline"].startswith("1-for-20")
    assert "ipo" in matches
    assert "ipo" not in found(rows, name="Blue Acquisition Corp", first_trade_date=rows[0]["date"])
    assert "reverse-split" not in found(rows, splits=[{"date": splits[0]["date"], "ratio": 4}])


def test_every_screen_survives_a_short_history() -> None:
    for count in (0, 1, 2, 30, 70, 210):
        found(candles(rising(count)), short_percent_float=30, float_shares=5e6, revenue_growth_percent=50, first_trade_date="2026-12-01")


def test_position_limit_follows_the_course_steps() -> None:
    def limit(**facts: Any) -> int:
        facts = {"symbol": "TEST", "as_of": LAST.isoformat(), **facts}
        return position_limit(facts, identity(facts, CONFIG), classify(facts, CONFIG), CONFIG)["percent"]

    assert limit(market_cap=2e11) == 20
    assert limit(market_cap=5e10) == 15
    assert limit(market_cap=5e10, revenue_growth_percent=40, dividend_yield=0, beta=1.8) == 10
    assert limit(market_cap=5e10, industry="Biotechnology") == 5
    assert limit(symbol="SPY") == 100


def test_unknown_facts_are_not_counted_as_risk() -> None:
    profile = identity({}, CONFIG)
    assert profile["score"] == 0 and profile["known"] == 0


def test_yahoo_fractions_become_percent() -> None:
    fields = _profile_fields({"revenueGrowth": 1.3, "sharesShort": 120, "sharesShortPriorMonth": 100, "marketCap": 1})
    assert fields["info_revenue_growth_percent"] == 130
    assert fields["short_change_percent"] == 20
    assert fields["dividend_yield"] == 0
    assert _profile_fields({})["dividend_yield"] is None


def test_finviz_snapshot_reads_label_and_value_cells() -> None:
    html = '<table class="js-snapshot-table"><tr><td>Index</td><td><b>S&amp;P 500</b></td><td>P/E</td><td>-</td></tr></table><table><tr><td>Other</td><td>1</td></tr></table>'
    assert parse_finviz_snapshot(html) == {"Index": "S&P 500"}
    assert parse_finviz_snapshot("<p>Changed page</p>") == {}


def test_finviz_fills_company_facts() -> None:
    html = """<a href="/screener/stocks?v=111&f=sec_financial" class="quote-header_category" title="Financial">Financial</a>
    <a href="/screener/stocks?v=111&f=industry_banks" class="quote-header_category" title="Banks &amp; Loans">Banks</a>
    <a href="/screener/stocks?v=111&f=geo_usa" class="quote-header_category" title="USA">USA</a>
    <h2 class="quote-header_ticker-wrapper_company text-lg"> <a href="#">Big &amp; Bank
 Inc</a> </h2><h2>Other</h2>
    <div class="quote_profile-bio">Lends <b>money</b>.</div><div>Other</div>"""
    profile = parse_finviz_profile(html)
    assert profile == {"Sector": "Financial", "Industry": "Banks & Loans", "Description": "Lends money.", "Company": "Big & Bank Inc"}
    facts = company_facts(
        profile | {"Market Cap": "501.56B", "Shs Float": "2.21B", "Short Float": "2.28%", "Dividend TTM": "2.12 (2.25%)", "EPS (ttm)": "-1.43", "IPO": "Sep 30, 2020", "Earnings": "Jan 28 AMC"},
        date(2026, 12, 25),
    )
    assert facts["name"] == "Big & Bank Inc"
    assert facts["sector"] == "Financial Services" and facts["market_cap"] == 501.56e9 and facts["float_shares"] == 2.21e9
    assert (facts["short_percent_float"], facts["dividend_yield"], facts["trailing_eps"]) == (2.28, 2.25, -1.43)
    assert (facts["first_trade_date"], facts["next_earnings"]) == ("2020-09-30", "2027-01-28")
    assert "beta" not in facts
    # A past report is not a coming one, and an empty page proves nothing about dividends.
    assert "next_earnings" not in company_facts({"Earnings": "Nov 02 AMC"}, date(2026, 12, 25))
    assert company_facts({}, date(2026, 12, 25)) == {}


def fmp_with(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, answers: dict[str, Any], **kwargs: Any) -> tuple[FMPProvider, list[str]]:
    calls: list[str] = []

    def fake(request: Any, timeout: float) -> Any:
        assert "secret" not in request.full_url
        path = request.full_url.split("/stable/")[1]
        calls.append(path)
        answer = next((value for start, value in answers.items() if path.startswith(start)), 402)
        if isinstance(answer, int):
            raise HTTPError(request.full_url, answer, "", None, None)  # type: ignore[arg-type]
        return BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr("backend.app.fmp.urlopen", fake)
    return FMPProvider(SQLiteCache(tmp_path / "fmp.sqlite3"), "secret", CONFIG["fmp"], **kwargs), calls


def test_fmp_fills_report_and_macro_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    provider, calls = fmp_with(monkeypatch, tmp_path, {
        "earnings": [{"date": "2027-02-01", "epsActual": None, "epsEstimated": 0.52, "revenueEstimated": 2.6e9}, {"date": "2026-11-02", "epsActual": 0.44}],
        "price-target": [{"targetLow": 80, "targetMedian": 245, "targetHigh": 262}],
        "grades": [{"strongBuy": 1, "buy": 16, "hold": 9, "sell": 3, "strongSell": 0}],
        "economic-indicators?name=CPI": [{"date": "2026-11-01", "value": 103.0}, {"date": "2025-11-01", "value": 100.0}],
        "economic-indicators?name=unemployment": [{"date": "2026-11-01", "value": 4}],
    })
    facts = provider.stock_facts("TEST", LAST) | {"economy": provider.economy(LAST)}
    provider.stock_facts("TEST", LAST)
    assert len(calls) == 7, "saved answers must not use up the daily calls"
    result = card({"history": candles(rising()), "next_earnings": "2027-02-01", "target_mean_price": 100.0}, {"fmp": facts})
    rows = {row["label"]: row for section in result["sections"] for row in section["rows"]}
    assert rows["Economic Announcements (Macro)"]["value"] == "Inflation 3% · Unemployment 4%"
    assert "earnings per share 0.52" in rows["Company Announcements (Micro)"]["detail"]
    assert "17 buy, 9 hold, 3 sell" in rows["Forward Pricing (Analysts)"]["detail"]


def test_fmp_is_off_on_the_hosted_site_and_skips_uncovered_stocks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hosted, calls = fmp_with(monkeypatch, tmp_path, {}, hosted=True)
    assert (hosted.enabled, hosted.stock_facts("TEST", LAST), hosted.economy(LAST), calls) == (False, {}, {}, [])
    local, calls = fmp_with(monkeypatch, tmp_path, {})
    assert local.stock_facts("TEST", LAST) == {} and local.stock_facts("TEST", LAST) == {}
    assert len(calls) == 1


def test_missing_short_reading_does_not_block_the_week(tmp_path: Path) -> None:
    cache = SQLiteCache(tmp_path / "x.sqlite3")
    for percent in (None, 12.5, 14.0):
        cache.save_short_snapshot("TEST", "2026-W52", percent, None, "2026-12-25")
    assert [item["short_percent_float"] for item in cache.get_short_snapshots("TEST")] == [12.5]


def test_news_search_keeps_only_headlines_about_the_stock(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeSearch:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            self.news = [
                {"title": "About it", "link": "https://example.com/a", "relatedTickers": ["TEST"]},
                {"title": "Not about it", "link": "https://example.com/b", "relatedTickers": ["OTHER"]},
            ]

    monkeypatch.setattr("backend.app.provider.yf.Search", FakeSearch)
    assert [item["title"] for item in YFinanceProvider._search_news("TEST")] == ["About it"]


def card(stock: dict[str, Any], extras: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = {"symbol": "TEST", "name": "Test Inc", "warnings": [], "news": [], **stock}
    return build_course_card(analyze_stock(raw, CONFIG), complete_weekly_candles(raw["history"]), CONFIG, extras or {})


def test_card_with_only_prices_marks_the_rest_as_missing() -> None:
    result = card({"history": candles(rising())})
    rows = {row["label"]: row for section in result["sections"] for row in section["rows"]}
    assert rows["Market Cap"]["status"] == "missing"
    assert rows["Acquisition Potential"]["status"] == "missing"
    assert rows["Gaps"]["status"] == "info"
    assert result["filled"] + result["yours"] < result["total"]
    assert card({"history": candles(rising(5))})["plan"] is None


def test_card_fills_rows_and_plan_levels_make_sense() -> None:
    result = card({
        "history": candles(rising()), "market_cap": 5e9, "float_shares": 4e7, "short_percent_float": 12.0,
        "news": [{"title": "Test Inc agrees to buyout", "url": "https://example.com"}], "target_mean_price": 120.0,
        "earnings_dates": [{"date": "2026-10-20T16:30:00-04:00", "reported_eps": 0.2}, {"date": "2026-07-20T16:30:00-04:00", "reported_eps": -0.1}],
    }, {"finviz": {"Index": "RUT"}, "peers": {"symbols": ["AAA"]}})
    rows = {row["label"]: row for section in result["sections"] for row in section["rows"]}
    assert rows["Index"]["value"] == "RUT"
    assert rows["EPS Turning Point"]["value"] == "Turned from loss to profit"
    assert rows["Acquisition Potential"]["value"] == "1 related headline"
    assert rows["Short Balance"]["status"] == "watch"
    plan = result["plan"]
    assert plan["stop"] < plan["entry"]
    assert plan["target"] is None or plan["target"] >= plan["entry"] * 1.1


class FakeSource:
    session = LAST.isoformat()

    def __init__(self) -> None:
        strong = {"open": 101, "high": 108, "low": 100.5, "close": 107, "volume": 3_000_000}
        self.rows = {"WIN": flat_then([strong]), "DULL": candles([100.0] * 400)}

    def last_session(self) -> str:
        return self.session

    def universe(self) -> dict[str, dict[str, Any]]:
        base = {
            "sector": "Technology", "exchange": "NYSE", "average_volume": 1_000_000, "market_cap": 5e9,
            "shares_outstanding": 5e7, "first_trade_date": "2000-01-03", "next_earnings": None, "sma50": 100.0, "sma200": 101.0,
        }
        return {
            "WIN": base | {"symbol": "WIN", "name": "Win", "price": 107.0, "change_percent": 7.0, "volume": 3_000_000, "year_high": 108.0, "year_low": 98.0},
            "DULL": base | {"symbol": "DULL", "name": "Dull", "price": 100.0, "change_percent": 0.0, "volume": 1_000_000, "year_high": 140.0, "year_low": 90.0},
        }

    def symbols_where(self, _field: str, _minimum: float) -> set[str]:
        return set()

    def histories(self, symbols: list[str]) -> Any:
        assert symbols == ["WIN"]
        yield "WIN", self.rows["WIN"], []

    def details(self, _symbol: str) -> dict[str, Any]:
        return {"industry": "Software", "float_shares": 4e7, "short_percent_float": 3.0}


def test_scan_saves_lists_and_counts_sessions(tmp_path: Path) -> None:
    cache = SQLiteCache(tmp_path / "scan.sqlite3")
    source = FakeSource()
    scanner = DailyScanner(cache, source, CONFIG)  # type: ignore[arg-type]
    assert ideas_response(cache, scanner)["session"] is None
    cache.save_screen("2026-12-23", "_summary", {"session": "2026-12-23"})
    summary = scanner.run()
    assert summary["stocks_checked"] == 2 and summary["candidates"] == 1
    result = ideas_response(cache, scanner)
    assert result["session"] == source.session
    match = next(screen for screen in result["screens"] if screen["id"] == "breakout")["matches"][0]
    assert match["symbol"] == "WIN" and match["is_new"] and match["short_percent_float"] == 3.0
    assert len(result["screens"]) == len(SCREENS)


def test_failed_details_do_not_stop_the_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = FakeSource()
    monkeypatch.setattr(source, "details", lambda _symbol: 1 / 0)
    cache = SQLiteCache(tmp_path / "scan.sqlite3")
    DailyScanner(cache, source, CONFIG).run()  # type: ignore[arg-type]
    row = cache.get_screens([source.session])[source.session]["breakout"]["matches"][0]
    assert row["float_shares"] is None


def test_incomplete_candles_do_not_become_a_finished_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = FakeSource()
    monkeypatch.setattr(source, "histories", lambda _symbols: iter(()))
    cache = SQLiteCache(tmp_path / "scan.sqlite3")
    with pytest.raises(RuntimeError, match="only 0 of 1"):
        DailyScanner(cache, source, CONFIG).run()  # type: ignore[arg-type]
    assert cache.get_screen_sessions(5) == []


def test_missing_candles_are_requested_again(monkeypatch: pytest.MonkeyPatch) -> None:
    source = MarketDataSource(None, CONFIG["screens"], 250_000)  # type: ignore[arg-type]
    answers = [[], [("AAA", [], []), ("BBB", [], [])]]
    monkeypatch.setattr(source, "_history_batch", lambda _batch: answers.pop(0))
    monkeypatch.setattr("backend.app.market_data.time.sleep", lambda _seconds: None)
    assert [item[0] for item in source.histories(["AAA", "BBB"])] == ["AAA", "BBB"]


def test_scan_waits_when_yahoo_limits_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    source = MarketDataSource(None, CONFIG["screens"], 250_000)  # type: ignore[arg-type]
    waits: list[float] = []
    monkeypatch.setattr("backend.app.market_data.time.sleep", waits.append)
    answers: list[Any] = [YFRateLimitError(), YFRateLimitError(), {"quotes": []}]

    def screen(*_args: Any, **_kwargs: Any) -> Any:
        answer = answers.pop(0) if answers else YFRateLimitError()
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("backend.app.market_data.yf.screen", screen)
    assert source._page(None, 0) == {"quotes": []}  # type: ignore[arg-type]
    assert len(waits) == 2
    with pytest.raises(DataProviderError, match="limiting"):
        source.symbols_where("quarterlyrevenuegrowth.quarterly", 20)


def test_stock_page_survives_an_empty_yahoo_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class BlockedTicker:
        news: list[Any] = []

        def get_info(self) -> None:
            return None

        def history(self, **_kwargs: Any) -> pd.DataFrame:
            days = pd.date_range("2026-01-05", periods=5, freq="B", tz="America/New_York")
            return pd.DataFrame({name: [10.0] * 5 for name in ("Open", "High", "Low", "Close", "Volume")}, index=days)

    monkeypatch.setattr("backend.app.provider.yf.Ticker", lambda _symbol: BlockedTicker())
    monkeypatch.setattr(YFinanceProvider, "_search_news", staticmethod(lambda _symbol: []))
    result = YFinanceProvider(SQLiteCache(tmp_path / "x.sqlite3"), 900, 900, 300).get_stock("KO")
    assert len(result["history"]) == 5 and result["market_cap"] is None
    assert any("profile" in warning for warning in result["warnings"])


def test_old_lists_are_removed(tmp_path: Path) -> None:
    cache = SQLiteCache(tmp_path / "scan.sqlite3")
    for day in range(1, 6):
        cache.save_screen(f"2026-12-0{day}", "_summary", {})
    cache.prune_screens(3)
    assert cache.get_screen_sessions(10) == ["2026-12-05", "2026-12-04", "2026-12-03"]


def test_quiet_stock_is_not_a_candidate() -> None:
    dull = FakeSource().universe()["DULL"]
    assert candidate_priority(dull, set(), set(), LAST, CONFIG) == 0
    assert candidate_priority(dull | {"year_high": 101.0}, set(), set(), LAST, CONFIG) > 0


def fast_fall(sessions: int = 30) -> list[dict[str, Any]]:
    """A base at 50 with several touches, a climb to 100, and a fall back to 50."""
    base = [50 + 5 * abs((i % 40) - 20) / 20 for i in range(280)]
    climb = [50 + i for i in range(1, 51)]
    fall = [100 - 48 * i / sessions for i in range(1, sessions + 1)]
    return candles(base + climb + fall)


def test_fast_fall_to_old_support() -> None:
    match = found(fast_fall())["halved"]
    assert match["level"] == pytest.approx(50, abs=1.5)
    assert match["cautions"]
    # A slow fall, and a price in the middle of the climb without old support, are different cases.
    assert "halved" not in found(fast_fall(90))
    assert "halved" not in found(candles([20.0] * 280 + [20 + 0.8 * i for i in range(1, 101)] + [100 - 1.6 * i for i in range(1, 31)]))
    assert "halved" not in found(candles(rising()))


@pytest.mark.parametrize("name, category, quote_type, expected", [
    ("Direxion Daily Semiconductor Bu", "Trading--Leveraged Equity", "ETF", True),
    ("ProShares UltraPro QQQ", None, "ETF", True),
    ("SOXL", "Equity - Leveraged / Inverse", "ETF", True),
    ("iShares 0-3 Month Treasury Bond ETF", "Ultrashort Bond", "ETF", False),
    ("Ultrapro Tools 2X Inc", None, "EQUITY", False),
])
def test_leveraged_funds_are_recognized(name: str, category: str | None, quote_type: str, expected: bool) -> None:
    assert is_leveraged_fund({"name": name, "fund_category": category, "quote_type": quote_type}) is expected


@pytest.mark.parametrize("days, near", [(5, True), (14, True), (15, False), (-3, False), (None, False)])
def test_near_report_is_the_first_warning(days: int | None, near: bool) -> None:
    report = None if days is None else (LAST + timedelta(days=days)).isoformat()
    result = card({"history": candles(rising()), "next_earnings": report, "sector": "Energy"})
    rules = result["trade_rules"]
    assert (rules["report_near"], rules["sector"], rules["leveraged"]) == (near, "Energy", False)
    assert any("before it" in text for text in result["against"]) is near


def test_leveraged_fund_counts_as_speculative() -> None:
    result = card({"history": candles(rising()), "quote_type": "ETF", "fund_category": "Trading--Leveraged Equity"})
    assert result["trade_rules"]["leveraged"] and result["trade_rules"]["speculative"]
    assert result["against"][0].startswith("Leveraged fund")


def test_finviz_category_marks_a_leveraged_fund() -> None:
    facts = company_facts({"Asset Type": "Equities (Stocks)", "Category": "Equity - Leveraged / Inverse"}, LAST)
    assert is_leveraged_fund({"name": "SOXL", **facts})
