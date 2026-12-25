from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.app.cache import SQLiteCache
from backend.app.scanner import DailyScanner
from backend.app.screener import COLUMNS, home_picks, quote_row, screener_response
from backend.app.setups import SCREENS
from backend.tests.test_course import CONFIG, FakeSource

QUOTE: dict[str, Any] = {
    "symbol": "GAP", "name": "Gap Inc", "sector": "Technology", "price": 110.0, "previous_close": 100.0, "open": 105.0,
    "day_high": 111.0, "day_low": 103.0, "change_percent": 10.0, "volume": 3e6, "average_volume": 1e6, "year_high": 111.0,
    "year_low": 50.0, "sma50": 90.0, "sma200": 80.0, "first_trade_date": "2026-12-14", "next_earnings": "2026-12-01",
}


def test_quote_row_reads_the_gap_and_the_day() -> None:
    row = quote_row(QUOTE, "2026-12-24")
    assert set(row) == set(COLUMNS)
    assert (row["gap"], row["gap_open"], row["new_high"], row["trend"]) == (5.0, True, True, "Rising")
    assert (row["relative_volume"], row["days_listed"], row["days_to_report"]) == (3.0, 10, None)
    assert row["below_high"] == 0.9
    assert quote_row(QUOTE | {"day_low": 99.0}, "2026-12-24")["gap_open"] is False
    down = quote_row(QUOTE | {"open": 95.0, "day_high": 98.0, "day_low": 90.0, "price": 92.0}, "2026-12-24")
    assert (down["gap"], down["gap_open"], down["new_high"]) == (-5.0, True, False)


def test_missing_quote_fields_stay_unknown() -> None:
    row = quote_row({"symbol": "X", "name": "X", "sector": "Energy", "price": 5.0}, "2026-12-24")
    assert all(row[name] is None for name in ("gap", "gap_open", "relative_volume", "trend", "below_high", "new_high", "close_position"))


def test_scan_saves_every_stock_for_the_screener(tmp_path: Path) -> None:
    cache = SQLiteCache(tmp_path / "scan.sqlite3")
    assert screener_response(cache, CONFIG)["rows"] == []
    source = FakeSource()
    DailyScanner(cache, source, CONFIG).run()  # type: ignore[arg-type]
    result = screener_response(cache, CONFIG)
    assert result["session"] == source.session
    rows = {row[0]: dict(zip(result["columns"], row, strict=True)) for row in result["rows"]}
    assert set(rows) == {"WIN", "DULL"}
    assert ["breakout", 0] in rows["WIN"]["setups"] and rows["WIN"]["industry"] == "Software"
    assert rows["DULL"]["month"] is None and rows["DULL"]["setups"] == []


def test_presets_use_known_filters() -> None:
    known = {*COLUMNS, "float", "short", "setup", "setup_day"}
    presets = screener_response(type("Empty", (), {"get": lambda *_: None})(), CONFIG)["presets"]  # type: ignore[arg-type]
    assert len({preset["id"] for preset in presets}) == len(presets)
    for preset in presets:
        assert set(preset["filters"]) <= known, preset["id"]
        assert preset["lesson"] and preset["text"]
    screens = {screen.id for screen in SCREENS}
    assert {name for group in CONFIG["home"]["groups"] for name in group["screens"]} <= screens
    assert {preset["filters"]["setup"] for preset in presets if "setup" in preset["filters"]} <= screens


def match(symbol: str, score: int, change: float = 1.0) -> dict[str, Any]:
    return {"symbol": symbol, "score": score, "factors": [{}] * 5, "change_percent": change, "relative_volume": 1.0}


def test_home_shows_stocks_with_several_reasons_first_and_only_once() -> None:
    screens = [{"id": screen.id, "title": screen.title, "matches": []} for screen in SCREENS]
    lists = {screen["id"]: screen["matches"] for screen in screens}
    lists["gap"] += [match("ONE", 5), match("TWO", 3), match("FELL", 5, -9.0)]
    lists["breakout"] += [match("TWO", 4)]
    lists["squeeze"] += [match("TWO", 5), match("SHORT", 2)]
    groups = {group["id"]: group["picks"] for group in home_picks(screens, CONFIG)}
    assert [pick["match"]["symbol"] for pick in groups["momentum"]] == ["TWO", "ONE"]
    assert groups["momentum"][0]["match"]["score"] == 4
    assert len(groups["momentum"][0]["lists"]) == 3
    assert [pick["match"]["symbol"] for pick in groups["shorts"]] == ["SHORT"]


