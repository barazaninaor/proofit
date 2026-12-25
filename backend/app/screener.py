"""The Screener table: one row for each US stock of the daily scan, and the picks for the Home page.

The scan saves the finished table, because the hosted server cannot ask Yahoo for the whole market.
The page filters the rows itself, so changing a filter needs no request.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from .cache import CacheStore
from .setups import SCREENS
from .technicals import Bars, average_range_percent, percent_change, relative_volume, rounded

TABLE_KEY = "screener:v1"
KEEP_SECONDS = 60 * 24 * 60 * 60

COLUMNS = (
    "symbol", "name", "sector", "exchange", "industry", "price", "change", "gap", "gap_open", "from_open", "close_position",
    "volume", "average_volume", "relative_volume", "market_cap", "float_shares", "shares_outstanding",
    "short_percent", "short_at_least", "growing", "below_high", "above_low", "new_high", "new_low", "year_range",
    "from_sma50", "from_sma200", "trend", "week", "month", "quarter", "daily_range",
    "days_listed", "days_to_report", "setups",
)


def _apart(value: float | None, base: float | None) -> float | None:
    return percent_change(value, base) if value is not None and base else None


def quote_row(quote: dict[str, Any], session: str) -> dict[str, Any]:
    """Everything that the quote of the completed session tells, without candles."""
    price, before, opened = quote["price"], quote.get("previous_close"), quote.get("open")
    high, low = quote.get("day_high"), quote.get("day_low")
    year_high, year_low = quote.get("year_high"), quote.get("year_low")
    short, long = quote.get("sma50"), quote.get("sma200")
    gap = _apart(opened, before)
    today = date.fromisoformat(session)
    listed, report = quote.get("first_trade_date"), quote.get("next_earnings")
    days_to_report = (date.fromisoformat(report) - today).days if report else None
    below_high = _apart(price, year_high)
    return {
        "symbol": quote["symbol"], "name": quote["name"], "sector": quote["sector"], "exchange": quote.get("exchange"),
        "industry": None, "price": rounded(price), "change": rounded(quote.get("change_percent")), "gap": gap,
        # A gap is open while the price has not come back to the close before it.
        "gap_open": None if not gap or low is None or high is None else low > before if gap > 0 else high < before,
        "from_open": _apart(price, opened),
        "close_position": rounded((price - low) / (high - low)) if high is not None and low is not None and high > low else None,
        "volume": quote.get("volume"), "average_volume": quote.get("average_volume"),
        "relative_volume": rounded(quote["volume"] / quote["average_volume"]) if quote.get("volume") is not None and quote.get("average_volume") else None,
        "market_cap": quote.get("market_cap"), "float_shares": None, "shares_outstanding": quote.get("shares_outstanding"),
        "short_percent": None, "short_at_least": None, "growing": None,
        "below_high": None if below_high is None else max(0.0, -below_high), "above_low": _apart(price, year_low),
        "new_high": high >= year_high if high is not None and year_high else None,
        "new_low": low <= year_low if low is not None and year_low else None,
        "year_range": rounded(year_high / year_low) if year_high and year_low else None,
        "from_sma50": _apart(price, short), "from_sma200": _apart(price, long),
        "trend": None if not short or not long else "Rising" if price > short > long else "Falling" if price < short < long else "Mixed",
        "week": None, "month": None, "quarter": None, "daily_range": None,
        "days_listed": (today - date.fromisoformat(listed)).days if listed else None,
        "days_to_report": days_to_report if days_to_report is not None and days_to_report >= 0 else None,
        "setups": [],
    }


def add_candles(row: dict[str, Any], bars: Bars, volume_period: int) -> None:
    close = float(bars.close[-1])
    for name, sessions in (("week", 5), ("month", 21), ("quarter", 63)):
        row[name] = percent_change(close, float(bars.close[-sessions - 1])) if len(bars) > sessions else None
    row["daily_range"] = average_range_percent(bars, 21)
    volume = relative_volume(bars, len(bars) - 1, volume_period)
    if volume is not None:
        row["relative_volume"] = volume


def add_details(row: dict[str, Any], facts: dict[str, Any]) -> None:
    row.update(
        industry=facts.get("industry"), float_shares=facts.get("float_shares"),
        short_percent=rounded(facts.get("short_percent_float")),
    )


def save_table(cache: CacheStore, session: str, rows: list[dict[str, Any]], candles_read: int) -> None:
    cache.set(TABLE_KEY, {
        "session": session, "candles_read": candles_read, "columns": COLUMNS,
        "rows": [[row[name] for name in COLUMNS] for row in rows],
    }, KEEP_SECONDS)


def screener_response(cache: CacheStore, config: dict[str, Any]) -> dict[str, Any]:
    table = cache.get(TABLE_KEY) or {"session": None, "candles_read": 0, "columns": COLUMNS, "rows": []}
    courses = [
        {"id": screen.id, "title": screen.title, "group": "Course Setups", "lesson": screen.lesson, "text": screen.rule, "filters": {"setup": screen.id}}
        for screen in SCREENS
    ]
    return {**table, "presets": [*config["screener"]["presets"], *courses]}


def home_picks(screens: list[dict[str, Any]], config: dict[str, Any]) -> list[dict[str, Any]]:
    """Stocks of the latest lists that have the most course reasons at once, in the groups of the settings.

    The order is a reading order, not a probability: more lists first, then the share of course factors met.
    """
    rules = config["home"]
    lists = {screen["id"]: screen for screen in screens}
    titles = {screen_id: screen["title"] for screen_id, screen in lists.items()}
    everywhere: dict[str, list[str]] = {}
    for screen in screens:
        for match in screen["matches"]:
            everywhere.setdefault(match["symbol"], []).append(screen["id"])
    groups, shown = [], set()
    for group in rules["groups"]:
        found: dict[str, dict[str, Any]] = {}
        for screen_id in group["screens"]:
            for match in lists.get(screen_id, {"matches": []})["matches"]:
                symbol, change = match["symbol"], match.get("change_percent") or 0
                if symbol in shown or change <= -rules["maximum_fall_percent"]:
                    continue
                share = match["score"] / max(1, len(match["factors"]))
                if symbol not in found or share > found[symbol]["share"]:
                    found[symbol] = {"match": match, "share": share, "screen": titles[screen_id]}
        ranked = sorted(found.items(), key=lambda item: (
            -sum(screen_id in group["screens"] for screen_id in everywhere[item[0]]), -item[1]["share"],
            -(item[1]["match"].get("relative_volume") or 0), item[0],
        ))[:rules["picks_per_group"]]
        shown.update(symbol for symbol, _pick in ranked)
        groups.append({
            "id": group["id"], "title": group["title"], "text": group["text"],
            "picks": [{"match": pick["match"], "screen": pick["screen"], "lists": [titles[i] for i in everywhere[symbol]]} for symbol, pick in ranked],
        })
    return groups
