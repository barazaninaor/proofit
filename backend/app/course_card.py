"""The course spreadsheet as data: one row for every criterion.

Rows are readable text, because the sheet mixes numbers, dates and names.
Status: good, watch, info, missing (no source or no data), user (the trader decides).
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from . import technicals as ta
from .identity import classify, identity, is_leveraged_fund, position_limit
from .setups import detect_setups, trend_name

Row = dict[str, Any]
NA = "N/A"


def money(value: float | None) -> str:
    if value is None:
        return NA
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(value) >= size:
            return f"{'-' if value < 0 else ''}${abs(value) / size:.2f}{unit}"
    return f"{'-' if value < 0 else ''}${abs(value):.2f}"


def count(value: float | None) -> str:
    return NA if value is None else money(value).replace("$", "") if abs(value) >= 1e3 else f"{value:g}"


def pct(value: float | None, sign: bool = True, digits: int = 1) -> str:
    return NA if value is None else f"{value:{'+' if sign else ''}.{digits}f}%"


def _tone(value: float | None) -> str | None:
    return None if value is None or value == 0 else "up" if value > 0 else "down"


def row(label: str, value: str | None, detail: str = "", status: str = "info", source: str = "", **extra: Any) -> Row:
    missing = value is None or value == NA
    return {
        "label": label, "value": NA if missing else value, "detail": detail,
        "status": "missing" if missing and status != "user" else status, "source": source, **extra,
    }


def plural(number: int, word: str) -> str:
    return f"{number} {word}{'' if number == 1 else 'es' if word.endswith('ch') else 's'}"


def part(label: str, value: float | None) -> dict[str, Any]:
    return {"label": label, "value": pct(value), "tone": _tone(value)}


def _headlines(news: list[dict[str, Any]], words: list[str]) -> list[dict[str, Any]]:
    pattern = re.compile(r"\b(" + "|".join(re.escape(word) for word in words) + r")\b", re.IGNORECASE)
    return [item for item in news if pattern.search(item.get("title") or "")]


def _fmp_notes(fmp: dict[str, Any], shown_date: str | None) -> tuple[str, str]:
    """Texts that FMP adds to the report row and to the analyst row."""
    report, targets, grades = fmp.get("next_report") or {}, fmp.get("targets") or {}, fmp.get("grades") or {}
    expected = [text for text, value in (
        (f"earnings per share {report.get('eps_estimate')}", report.get("eps_estimate")),
        (f"revenue {money(report.get('revenue_estimate'))}", report.get("revenue_estimate")),
    ) if value is not None]
    notes = [f" Expected: {', '.join(expected)} (FMP)."] if expected else []
    if report and shown_date and report["date"] != shown_date:
        notes.append(f" FMP shows {report['date']}.")
    analysts = ""
    if targets.get("median") is not None:
        analysts += f" FMP targets: median {money(targets['median'])}, from {money(targets.get('low'))} to {money(targets.get('high'))}."
    if sum(grades.values()):
        analysts += f" FMP ratings: {grades['buy']} buy, {grades['hold']} hold, {grades['sell']} sell."
    return "".join(notes), analysts


def _economy_row(economy: dict[str, Any]) -> dict[str, Any]:
    labels = (("inflation", "Inflation"), ("unemployment", "Unemployment"), ("fed_rate", "Fed rate"))
    known = [(label, economy[name]) for name, label in labels if economy.get(name)]
    links = [
        {"title": "Federal Reserve meeting calendar", "url": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"},
        {"title": "Inflation and jobs report calendar", "url": "https://www.bls.gov/schedule/"},
    ]
    if not known:
        return row("Economic Announcements (Macro)", None, "No free data source is connected. Check the dates of interest rate decisions, inflation and jobs reports.", links=links)
    return row(
        "Economic Announcements (Macro)", " · ".join(f"{label} {item['value']:g}%" for label, item in known),
        f"Latest monthly readings, {max(item['month'] for _label, item in known)}. The dates of coming announcements are not included, so check the calendars.",
        source="Financial Modeling Prep", links=links,
    )


def _earnings_turn(quarters: list[dict[str, Any]], years: list[dict[str, Any]]) -> tuple[str | None, str, str]:
    def series(items: list[dict[str, Any]]) -> list[tuple[str, float]]:
        return sorted((i["period"], i["eps"]) for i in items if i.get("eps") is not None)

    quarterly, annual = series(quarters), series(years)
    values = quarterly or annual
    if not values:
        return None, "Earnings per share are unavailable.", "missing"
    detail = " · ".join(f"{period[:7]}: {eps:.2f}" for period, eps in values[-5:])
    signs = [eps > 0 for _period, eps in values]
    if signs[-1] and not all(signs[:-1]):
        return "Turned from loss to profit", detail, "good"
    if not signs[-1] and any(signs[:-1]):
        return "Turned from profit to loss", detail, "watch"
    if annual and len(annual) > 1 and signs[-1] and annual[-2][1] <= 0 < annual[-1][1]:
        return "First profitable year", detail, "good"
    return ("Profitable, no turning point", detail, "info") if signs[-1] else ("Still losing money", detail, "watch")


def trade_reference(bars: ta.Bars, chart: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    """Levels that start the risk calculator. They come from the chart, not from a forecast."""
    rules, atr = config["position_limits"], chart["atr"]
    if atr is None:
        return None
    entry = float(bars.close[-1])
    floors = [(zone["price"], f"support tested {zone['touches']} times" if zone["touches"] > 1 else "last swing support") for zone in chart["levels"]["support"]]
    averages = chart["averages"]
    if averages:
        floors += [(averages["sma50"], "SMA50"), (averages["sma200"], "SMA200")]
    if chart["trend_line"]:
        floors.append((chart["trend_line"]["price"], "weekly trend line"))
    # A level closer than one ATR would be hit by ordinary daily movement.
    floors = sorted(((p, n) for p, n in floors if p and entry - p >= atr), reverse=True)
    if floors:
        level, stop_from = floors[0]
        stop = level - atr * rules["stop_buffer_atr"]
    else:
        stop, stop_from = entry - 2 * atr, "two daily ranges (ATR), no support below"
    ceilings = [(zone["price"], "resistance") for zone in chart["levels"]["resistance"]]
    ceilings.append((chart["year_high"], "52-week high"))
    if chart["fibonacci"]:
        ceilings += [(x["price"], f"Fibonacci extension {x['ratio']}") for x in chart["fibonacci"]["extensions"]]
    minimum = entry * (1 + rules["minimum_target_percent"] / 100)
    nearest = min((p for p, _n in ceilings if p > entry), default=None)
    ceilings = sorted((p, n) for p, n in ceilings if p >= minimum)
    target, target_from = ceilings[0] if ceilings else (None, None)
    if stop <= 0:
        return None
    risk = entry - stop
    ratio = None if target is None else (round(target, 2) - round(entry, 2)) / (round(entry, 2) - round(stop, 2))
    return {
        "entry": ta.rounded(entry), "stop": ta.rounded(stop), "stop_from": stop_from,
        "target": ta.rounded(target), "target_from": target_from,
        "nearest_resistance": ta.rounded(nearest),
        "risk_percent": ta.rounded(risk / entry * 100),
        "reward_percent": ta.rounded((target / entry - 1) * 100) if target else None,
        "risk_reward": ta.rounded(ratio),
    }


def build_course_card(stock: dict[str, Any], weekly_history: list[dict[str, Any]], config: dict[str, Any], extras: dict[str, Any]) -> dict[str, Any]:
    """`stock` is the analyzed report; `extras` holds Finviz statistics, peers and snapshots."""
    settings, criteria, screens = config["technicals"], config["criteria"], config["screens"]
    bars = ta.bars_from_history(stock["history"])
    weekly = ta.bars_from_history(weekly_history)
    finviz: dict[str, str] = extras.get("finviz") or {}
    period = config["indicators"]["average_volume_period"]
    as_of = bars.dates[-1]
    today = date.fromisoformat(as_of)
    price = float(bars.close[-1])
    splits = stock.get("splits") or []
    recent_splits = [s for s in splits if 0 <= (today - date.fromisoformat(s["date"])).days <= config["identity"]["reverse_split_days"]]
    growth = stock.get("revenue_growth_yoy")
    if growth is None:
        growth = stock.get("info_revenue_growth_percent")
    is_etf = stock.get("quote_type") == "ETF"
    atr = ta.average_true_range(bars, config["indicators"]["atr_period"])
    week_range, month_range = ta.average_range_percent(bars, 5), ta.average_range_percent(bars, 21)

    facts = {
        **{k: stock.get(k) for k in (
            "symbol", "name", "market_cap", "float_shares", "short_percent_float", "days_to_cover", "short_change_percent",
            "first_trade_date", "next_earnings", "beta", "dividend_yield", "industry", "sector", "trailing_pe", "trailing_eps",
            "year_range_ratio",
        )},
        "revenue_growth_percent": growth, "splits": splits, "as_of": as_of, "price": price,
        "average_volume": stock.get("average_volume_3m"), "volatility_month": month_range,
        "recent_reverse_split": any(s["ratio"] < 1 for s in recent_splits),
        "in_sp500": extras.get("in_sp500"),
        "gap_count": sum(1 for _ in ta.find_gaps(bars, settings, period)),
    }
    profile, kind = identity(facts, config), classify(facts, config)
    facts["speculative"] = profile["speculative"]
    limit = position_limit(facts, profile, kind, config)
    setups = detect_setups(bars, facts, config)

    gaps = ta.find_gaps(bars, settings, period, profile["speculative"])
    levels = ta.price_levels(bars, settings)
    averages = ta.moving_average_view(bars, settings)
    fib = ta.fibonacci(bars, config["indicators"]["fibonacci_retracement_levels"], settings)
    line, base, last_candle = ta.trend_line(weekly, settings), ta.consolidation(bars, settings), ta.candle(bars, settings)
    weekly_candle = ta.candle(weekly, settings)
    daily_trend, weekly_structure, daily_structure = trend_name(bars), ta.swing_structure(weekly, settings), ta.swing_structure(bars, settings)
    all_high, all_low = float(bars.high.max()), float(bars.low.min())
    year_high = float(bars.high[-settings["year_sessions"]:].max())
    rounds = ta.round_numbers(price)
    chart = {"atr": atr, "levels": levels, "averages": averages, "trend_line": line, "fibonacci": fib, "year_high": year_high}
    plan = trade_reference(bars, chart, config)
    # A Fibonacci extension is a guess above all known prices, so it never counts in favor of a trade.
    tested_target = bool(plan and plan["target_from"] and not plan["target_from"].startswith("Fibonacci"))
    news = stock.get("news") or []
    yahoo, candles = "Yahoo Finance", "Completed daily candles"

    def origin(field: str) -> str:
        if field in (stock.get("fmp_fields") or []):
            return "Financial Modeling Prep"
        return "Finviz" if field in (stock.get("finviz_fields") or []) else yahoo


    cap = stock.get("market_cap")
    shares = stock.get("float_shares")
    average_volume, volume = stock.get("average_volume_3m"), stock.get("relative_volume")
    short = stock.get("short_percent_float")
    performance = stock["performance"]
    trend_status = {"Rising": "good", "Falling": "watch"}
    peers = extras.get("peers") or {}
    days_to_report = (date.fromisoformat(facts["next_earnings"]) - today).days if facts["next_earnings"] else None
    if days_to_report is not None and days_to_report < 0:
        days_to_report = None

    def money_trend(items: list[dict[str, Any]], length: int, sessions: str) -> list[dict[str, Any]]:
        rows = sorted((i for i in items if i.get("revenue") is not None or i.get("net_income") is not None), key=lambda i: i["period"])
        return [{"period": i["period"][:length], "revenue": i.get("revenue"), "net_income": i.get("net_income"), "kind": sessions} for i in rows]

    annual = money_trend(stock.get("annual_financials") or [], 4, "year")
    quarterly = money_trend(stock.get("quarterly_financials") or [], 7, "quarter")
    revenues = [i["revenue"] for i in annual if i["revenue"]]
    annual_growth = ta.percent_change(revenues[-1], revenues[-2]) if len(revenues) > 1 and revenues[-2] > 0 else None

    general = [
        row("Chart Direction", daily_trend and f"{daily_trend} (daily)", " ".join(filter(None, [
            f"Weekly swings: {weekly_structure['trend'].lower()}." if weekly_structure else "",
            "Daily trend compares price, SMA50 and SMA200.",
        ])), trend_status.get(daily_trend or "", "info"), candles),
        row("Price", f"${price:,.2f}", f"{'Below' if price < criteria['price_below_usd'] else 'Above'} the $10 line of the course.",
            "watch" if price < criteria["price_below_usd"] else "info", candles),
        row("Market Cap", money(cap), stock.get("market_cap_class") or "", source=origin("market_cap")),
        row("Float", count(shares), "" if shares is None else next(
            (f"Below {limit_ / 1e6:.0f}M shares: moves are sharper." for limit_ in sorted(criteria["max_filter_options"]["float_shares"]) if shares < limit_),
            "Above 50M shares."), "watch" if shares is not None and shares < criteria["float_shares_watch"] else "info", origin("float_shares")),
        row("Relative and Average Volume", None if average_volume is None else f"{NA if volume is None else f'{volume:.2f}×'} · {count(average_volume)} a day",
            "Below the 250K course minimum: hard to get out." if average_volume is not None and average_volume < criteria["average_volume_3m_min"] else "Last session against the average of the three months before it.",
            "watch" if average_volume is not None and average_volume < criteria["average_volume_3m_min"] else "good" if (volume or 0) >= screens["breakout_volume"] else "info", candles),
        row("Exchange", extras.get("exchange_name") or stock.get("exchange"), source=origin("exchange")),
        row("Index", finviz.get("Index") or ("S&P 500" if facts["in_sp500"] else "Not in the S&P 500" if facts["in_sp500"] is False else None), source="Finviz" if finviz.get("Index") else "S&P 500 list"),
        row("Performance by Period", "", source=candles, parts=[part(label, performance.get(key)) for label, key in (
            ("Week", "week"), ("Month", "month"), ("Quarter", "quarter"), ("Half year", "half_year"), ("Year", "year"))]),
        row("52-Week Range", None if stock.get("year_range_ratio") is None else f"{stock['year_range_ratio']:.2f}×",
            f"{stock['year_low']:.2f} to {stock['year_high']:.2f}. The course looks for more than 2×." if stock.get("year_high") and stock.get("year_low") else "",
            "good" if (stock.get("year_range_ratio") or 0) > criteria["year_range_ratio_watch"] else "info", candles),
        row("Volatility (Week and Month)", None if month_range is None else f"{pct(week_range, False)} · {pct(month_range, False)}",
            f"Average daily range. ATR 14: {atr:.2f} ({atr / price * 100:.1f}% of the price)." if atr else "Average daily range.",
            "watch" if (month_range or 0) >= config["identity"]["high_volatility_percent"] else "info", candles),
        row("Sector and Industry", " · ".join(filter(None, [stock.get("sector"), stock.get("industry")])) or None, source=origin("sector")),
        row("What the Company Does", stock.get("industry") or ("Fund" if is_etf else None), stock.get("summary") or "", source=origin("summary"), long=True),
        row("Competitors", ", ".join(peers.get("symbols") or []) or None, source="Finviz", symbols=peers.get("symbols") or []),
        row("Revenue and Profit Trend", None if growth is None and not annual else f"Revenue {pct(growth)} from a year ago",
            f"Last full year: revenue {pct(annual_growth)}. Net income in the last quarter: {pct(stock.get('earnings_growth_yoy'))} from a year ago.",
            "info" if growth is None else "good" if growth >= config["classification"]["growth_revenue_percent"] else "watch" if growth < 0 else "info", yahoo,
            financials=annual[-5:] + quarterly[-5:]),
    ]

    reactions = stock.get("earnings_reactions") or []

    def correlation(value: float | None, name: str | None, sessions: int | None) -> tuple[str | None, str]:
        if value is None:
            return None, "Not enough shared sessions, or no matching ETF."
        strength = "Moves closely with it" if value >= 0.7 else "Partly moves with it" if value >= 0.4 else "Moves on its own"
        return f"{value:.2f} with {name}", f"{strength}, over {sessions} sessions."

    market, market_detail = correlation(stock.get("market_correlation"), stock.get("market_benchmark"), stock.get("market_correlation_sessions"))
    sector, sector_detail = correlation(stock.get("sector_correlation"), stock.get("sector_benchmark"), stock.get("sector_correlation_sessions"))
    peer_quarter, peer_correlation = peers.get("median_quarter_percent"), peers.get("median_correlation")
    correlations = [
        row("Stock and Its Reports", None if not reactions else f"{pct(stock.get('average_earnings_reaction'))} on average", "Change on the session after each report.", source=yahoo,
            parts=[part(item["date"], item["change_percent"]) for item in reactions]),
        row("With the Market", market, market_detail, source=candles),
        row("With the Sector ETF", sector, sector_detail, source=candles),
        row("With Competitors", None if peer_correlation is None else f"{peer_correlation:.2f} on average",
            f"Quarter: {pct(performance.get('quarter'))} against {pct(peer_quarter)} for the middle competitor. Size is in the Competitors table.",
            "good" if peer_quarter is not None and (performance.get("quarter") or -999) > peer_quarter else "info", "Finviz peers, Yahoo Finance prices"),
    ]

    holders, insiders = stock.get("institutional_holders") or [], stock.get("insider_trades") or []
    gurus = [f"{g['name']} ({h['name']})" for g in config["gurus"] for h in holders if g["fund"].lower() in h["name"].lower()]
    rising_holders = [h for h in holders if (h["change_percent"] or 0) > 0]
    buys, sells = [t for t in insiders if t["side"] == "buy"], [t for t in insiders if t["side"] == "sell"]
    fmp = extras.get("fmp") or {}
    report_note, analyst_note = _fmp_notes(fmp, facts["next_earnings"])
    acquisition = _headlines(news, config["headline_keywords"]["acquisition"])
    management = _headlines(news, config["headline_keywords"]["management"])
    change = stock.get("short_change_percent")

    def headline_count(found: list[dict[str, Any]]) -> str | None:
        return None if not news else plural(len(found), "related headline") if found else "No related headlines"

    snapshots = extras.get("short_snapshots") or []
    special = [
        row("Interesting Investors", None if not holders and not insiders else ", ".join(gurus) if gurus else f"{len(rising_holders)} of the {len(holders)} largest funds added shares" if holders else plural(len(buys), "insider purchase"),
            f"Institutions hold {pct(stock.get('institutions_percent'), False)}. Insiders in six months: {plural(len(buys), 'purchase')} ({money(sum(t['value'] or 0 for t in buys))}), {plural(len(sells), 'sale')} ({money(sum(t['value'] or 0 for t in sells))}). Only the ten largest holders are checked for the investors of lesson 2.",
            "good" if gurus or buys else "info", yahoo) if holders or insiders or stock.get("institutions_percent") is None else
        row("Interesting Investors", f"Institutions hold {pct(stock['institutions_percent'], False)}", f"Insiders hold {pct(stock.get('insiders_percent'), False)}. The names of the funds and the insider trades are unavailable.",
            source=origin("institutions_percent")),
        row("Acquisition Potential", headline_count(acquisition), "Searched in recent headlines only. Read the news before deciding.", "watch" if acquisition else "info", yahoo, links=acquisition),
        row("Management Changes", headline_count(management), "Searched in recent headlines only.", "watch" if management else "info", yahoo, links=management),
        row("News", plural(len(news), "recent headline") if news else None, source=yahoo, links=news),
        row("Short Balance", None if short is None else f"{short:.1f}% of float",
            f"Days to cover: {stock['days_to_cover'] if stock.get('days_to_cover') is not None else NA}. Shares short changed {pct(change)} in a month. Reported {stock.get('short_date') or NA}." + (f" {len(snapshots)} weekly readings saved." if len(snapshots) > 1 else ""),
            "watch" if (short or 0) >= criteria["short_percent_float_watch"] else "info", origin("short_percent_float")),
        row("Company Announcements (Micro)", None if days_to_report is None else f"Reports on {facts['next_earnings']}", "" if days_to_report is None else f"In {days_to_report} days. The date may be an estimate." + report_note,
            "watch" if days_to_report is not None and days_to_report <= screens["earnings_days"] else "info", origin("next_earnings")),
        _economy_row(fmp.get("economy") or {}),
    ]

    allocation = [
        row("Size Score", stock.get("market_cap_class"), "Smaller companies get a smaller share.", source="Course, lesson 11"),
        row("Class Score", kind["type"] or ("Fund" if is_etf else None), f"Based on: {', '.join(kind['reasons'])}." if kind["reasons"] else "", source="Course, lesson 9"),
        row("Stock Identity", f"{profile['level']} · {profile['score']} of {profile['known']} risk signs", ", ".join(profile["factors"]) or "No risk signs.", "watch" if profile["speculative"] else "info", "Course, lesson 1"),
        row("Percent of the Portfolio", f"Up to {limit['percent']}%", ". ".join(limit["steps"]) + ".", source="Course, lesson 11"),
        row("Needed Adjustments", None, "Compare with what you already hold: up to 30% in one sector.", "user", "Course", plan_key="adjustments"),
    ]

    open_gaps = [g for g in gaps if not g["filled"]]
    latest_gap = gaps[-1] if gaps else None
    structure = " ".join(filter(None, [
        f"Weekly trend line at {line['price']} with {line['touches']} touches." if line else "No rising weekly trend line.",
        f"Closest support {levels['support'][0]['price']} ({plural(levels['support'][0]['touches'], 'touch')})." if levels["support"] else "No support below in two years.",
        f"Closest resistance {levels['resistance'][0]['price']} ({plural(levels['resistance'][0]['touches'], 'touch')})." if levels["resistance"] else "No resistance above in two years.",
    ]))
    target, target_change = stock.get("target_mean_price"), ta.percent_change(stock["target_mean_price"], price) if stock.get("target_mean_price") else None
    pricing = [
        row("Price Action", f"Gap of {latest_gap['size_percent']:+.1f}% on {latest_gap['date']} ({latest_gap['type'].lower()})" if latest_gap else "No gaps of 3% or more in a year",
            f"Volume {latest_gap['relative_volume'] if latest_gap['relative_volume'] is not None else NA}× average, {latest_gap['score']} of 5 course factors. Look for the reason in the news of that day." if latest_gap else "", source=candles),
        row("Trend Line, Support and Resistance", " · ".join([
            f"Support {levels['support'][0]['price']}" if levels["support"] else "No support below",
            f"Resistance {levels['resistance'][0]['price']}" if levels["resistance"] else "No resistance above"]), structure, source="Candle bodies, two years"),
        row("Position Against the Main Trend Line", None if not line else f"{pct(line['distance_percent'])} from the line",
            f"Weekly line since {line['since']}, rising {line['yearly_slope_percent']:.0f}% a year." if line else "No rising weekly line with two or more lows.", "info" if not line else "good" if line["distance_percent"] >= 0 else "watch", "Weekly candles"),
        row("Forward Pricing (Analysts)", None if target is None else f"${target:,.2f} ({pct(target_change)})",
            ("The average target of the analysts." if stock.get("analyst_count") is None else f"{stock['analyst_count']:.0f} analysts, from {money(stock.get('target_low_price'))} to {money(stock.get('target_high_price'))}.") + f" Forward P/E: {stock['forward_pe'] if stock.get('forward_pe') is None else round(stock['forward_pe'], 1)}.".replace("None", NA) + analyst_note, source=origin("target_mean_price")),
        row("Forward Pricing (Yours)", None, "Set your target in the trade plan.", "user", "You", plan_key="target"),
    ]

    # Yahoo often leaves EPS out of the statements, but keeps it with the announcement dates.
    reported = [{"period": i["date"][:10], "eps": i["reported_eps"]} for i in stock.get("earnings_dates") or [] if i.get("reported_eps") is not None]
    turn, turn_detail, turn_status = _earnings_turn(reported[:9] or stock.get("quarterly_financials") or [], stock.get("annual_financials") or [])
    from_top = ta.percent_change(price, all_high)
    retraced = fib and fib["retraced_percent"]
    timing = [
        row("EPS Turning Point", turn, turn_detail, turn_status, yahoo),
        row("All-Time High and Low", f"{pct(from_top)} · {pct(ta.percent_change(price, all_low), digits=0)}", f"High {all_high:,.2f}, low {all_low:,.2f}, since {bars.dates[0]}. Adjusted for splits.", "good" if (from_top or -99) >= -3 else "info", candles),
        row("Distance From the Yearly High and Low", f"{pct(stock.get('distance_from_year_high_percent'))} · {pct(stock.get('distance_from_year_low_percent'))}", f"High {year_high:.2f}.", "good" if (stock.get("distance_from_year_high_percent") or -99) >= -5 else "info", candles),
        row("Several Charts (Weekly and Daily)", None if not weekly_structure and not daily_structure else f"Weekly {weekly_structure['trend'].lower() if weekly_structure else NA} · Daily {daily_structure['trend'].lower() if daily_structure else NA}",
            "Direction of the last two swing highs and lows. The course searches on the weekly chart and times on the daily.",
            "good" if weekly_structure and daily_structure and weekly_structure["trend"] == daily_structure["trend"] == "Rising" else "watch" if weekly_structure and weekly_structure["trend"] == "Falling" else "info", candles),
        row("Position Against the Moving Averages", None if not averages else f"{pct(averages['from_sma50_percent'])} from SMA50 · {pct(averages['from_sma200_percent'])} from SMA200",
            "" if not averages else f"The averages are {averages['tracks']}." + (f" SMA50 crossed {averages['cross']['direction']} on {averages['cross']['date']}." if averages["cross"] else "") + (" The price rides on SMA50." if averages["riding_sma50"] else ""),
            trend_status.get(daily_trend or "", "info"), candles),
        row("Gaps", f"{len(gaps)} in a year, {len(open_gaps)} still open", "Closest to today first.", source=candles, gaps=list(reversed(gaps))[:6]),
        row("Candles and Combinations", None if not last_candle else f"Daily: {last_candle['name']} ({last_candle['color']})",
            "" if not last_candle else f"{last_candle['meaning']}." + (f" Weekly: {weekly_candle['name'].lower()} ({weekly_candle['color']})." if weekly_candle else ""), source=candles),
        row("Round Numbers", None if not rounds else f"${rounds['below']:g} below · ${rounds['above']:g} above", "Many orders gather at round prices.", source=candles),
        row("Consolidation", f"{base['sessions']} sessions in a {base['width_percent']:.1f}% range" if base else "Not moving sideways now",
            f"From {base['bottom']} to {base['top']}. Volume {base['volume_ratio'] if base['volume_ratio'] is not None else NA}× the months before." if base else "", source=candles),
        row("Fibonacci", None if not fib else "Lost the whole advance" if retraced > 100 else f"Gave back {retraced:.0f}% of the advance",
            "" if not fib else f"From {fib['low']} ({fib['low_date']}) to {fib['high']} ({fib['high_date']}). " + ("More than 50%: the course treats the trend as cancelled." if fib["trend_cancelled"] else "Less than 50%: the trend still holds."),
            "info" if not fib else "watch" if fib["trend_cancelled"] else "good", candles, levels=fib["levels"] if fib else []),
        row("Risk and Reward", None if not plan or plan["risk_reward"] is None else f"1 : {plan['risk_reward']:.1f}",
            "" if not plan else f"Reference: stop {plan['stop']} ({plan['stop_from']}), target {plan['target'] if plan['target'] is not None else NA}" + (f" ({plan['target_from']})." if plan["target_from"] else "."),
            "info" if not plan or plan["risk_reward"] is None else "good" if tested_target and plan["risk_reward"] >= 2 else "watch" if plan["risk_reward"] < config["position_limits"]["minimum_risk_reward"] else "info", "Chart levels"),
    ]
    strategy = [
        row("Technique", ", ".join(s["title"] for s in setups) or "No course setup right now", "Detected on completed candles." if setups else "Waiting is also a decision.", "good" if setups else "info", "Course screens"),
        row("Horizon", None, "How long you plan to hold.", "user", "You", plan_key="horizon"),
        row("Goals (Price and Return)", None, "One exit or several steps.", "user", "You", plan_key="goals"),
        row("Entry Strategy", None, "What must happen before you enter.", "user", "You", plan_key="entry"),
    ]
    sections = [
        {"id": "general", "title": "General Data", "rows": general},
        {"id": "correlations", "title": "Correlations", "rows": correlations},
        {"id": "special", "title": "Special Matters", "rows": special},
        {"id": "allocation", "title": "Allocation", "rows": allocation},
        {"id": "pricing", "title": "Pricing", "rows": pricing},
        {"id": "timing", "title": "Timing and Potential", "rows": timing},
        {"id": "strategy", "title": "Strategy", "rows": strategy},
    ]
    habits = config["trade_rules"]
    leveraged = is_leveraged_fund(stock)
    report_near = days_to_report is not None and days_to_report <= habits["no_entry_before_report_days"]
    supports = [text for text, met in [
        *[(f"{s['title']}: {s['headline'][0].lower() + s['headline'][1:]}", True) for s in setups if s["id"] not in ("earnings", "ipo", "reverse-split", "halved")],
        ("Weekly and daily charts both rise", bool(weekly_structure and weekly_structure["trend"] == "Rising" and daily_trend == "Rising")),
        (f"Volume was {volume}× the average", (volume or 0) >= 2),
        ("Trades within 3% of its all-time high", (from_top or -99) >= -3),
        (f"Revenue grew {pct(growth)} in a year", (growth or 0) >= config["classification"]["growth_revenue_percent"] and all(s["id"] != "growth" for s in setups)),
        (f"Reward is {plan['risk_reward'] if plan else 0}× the risk at the reference levels", bool(tested_target and plan and (plan["risk_reward"] or 0) >= 2)),
    ] if met]
    against = [text for text, met in [
        ("Leveraged fund: it resets every day, so it is held for days or a few weeks", leveraged),
        (f"Reports in {days_to_report} days: do not open a swing trade before it, and take profit on an open one", report_near),
        ("The daily trend is falling", daily_trend == "Falling"),
        ("The weekly swings are falling", bool(weekly_structure and weekly_structure["trend"] == "Falling")),
        ("Lost the whole advance of the last year" if (retraced or 0) > 100 else f"Gave back {retraced or 0:.0f}% of the advance, more than half", bool(fib and fib["trend_cancelled"])),
        ("Reward is smaller than the risk at the reference levels", bool(plan and plan["risk_reward"] is not None and plan["risk_reward"] < 1)),
        ("Average volume is below 250K", average_volume is not None and average_volume < criteria["average_volume_3m_min"]),
        (f"{profile['level']} stock: {', '.join(f[0].lower() + f[1:] for f in profile['factors'][:3])}", profile["speculative"]),
        *[(caution, True) for s in setups if s["id"] in ("ipo", "reverse-split", "halved") for caution in s["cautions"]],
    ] if met]
    rows = [r for section in sections for r in section["rows"]]
    return {
        "sections": sections,
        "filled": sum(r["status"] not in ("missing", "user") for r in rows),
        "yours": sum(r["status"] == "user" for r in rows),
        "total": len(rows),
        "supports": supports[:3], "against": against[:3],
        "setups": setups, "identity": profile, "classification": kind, "position_limit": limit,
        "trade_rules": {
            "days_to_report": days_to_report, "report_near": report_near, "leveraged": leveraged,
            "speculative": profile["speculative"] or leveraged, "sector": stock.get("sector"),
            "maximum_sector_percent": config["portfolio_risk"]["maximum_sector_allocation_percent"], **habits,
        },
        "price": ta.rounded(price), "plan": plan, "levels": levels, "atr": atr, "as_of": as_of,
    }
