"""Course techniques as screens. A match lists the factors behind it.

Matches are ideas for the watchlist, not probabilities and not trade signals.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

import numpy as np

from . import technicals as ta
from .technicals import Bars

Factor = tuple[str, bool | None]
SPAC_NAME = re.compile(r"\b(acquisition|spac|blank check|capital corp\.? [ivx]+)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Screen:
    id: str
    title: str
    group: str
    lesson: str
    summary: str
    rule: str
    finviz: str
    detect: Callable[[Bars, dict[str, Any], dict[str, Any]], dict[str, Any] | None]


def _signal(
    bars: Bars, index: int, headline: str, factors: list[Factor], level: float | None = None,
    cautions: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "signal_date": bars.dates[index],
        "sessions_ago": len(bars) - 1 - index,
        "headline": headline,
        "level": ta.rounded(level),
        "factors": [{"label": label, "met": met} for label, met in factors],
        "score": sum(met is True for _label, met in factors),
        "cautions": cautions or [],
    }


def _recent(bars: Bars, config: dict[str, Any]) -> range:
    count = min(config["screens"]["signal_lookback_sessions"], len(bars) - 1)
    return range(len(bars) - 1, len(bars) - 1 - count, -1)


def _rv(bars: Bars, index: int, config: dict[str, Any]) -> float | None:
    return ta.relative_volume(bars, index, config["indicators"]["average_volume_period"])


def _position(bars: Bars, index: int) -> float:
    spread = float(bars.high[index] - bars.low[index])
    return float(bars.close[index] - bars.low[index]) / spread if spread > 0 else 0.5


def _change(bars: Bars, index: int) -> float:
    return (float(bars.close[index]) / float(bars.close[index - 1]) - 1) * 100


def trend_name(bars: Bars) -> str | None:
    if len(bars) < 200:
        return None
    close, short, long = float(bars.close[-1]), float(bars.close[-50:].mean()), float(bars.close[-200:].mean())
    return "Rising" if close > short > long else "Falling" if close < short < long else "Mixed"


def _below_high(bars: Bars, config: dict[str, Any]) -> float:
    high = float(bars.high[-config["technicals"]["year_sessions"]:].max())
    return (1 - float(bars.close[-1]) / high) * 100


def bars_until(bars: Bars, count: int) -> Bars:
    return Bars(bars.dates[:count], bars.open[:count], bars.high[:count], bars.low[:count], bars.close[:count], bars.volume[:count])


def _at_least(value: float | None, minimum: float) -> bool | None:
    return None if value is None else value >= minimum


def breakout(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    rules, chart = config["screens"], config["technicals"]
    for index in _recent(bars, config):
        prior = ta.prior_high(bars, index, chart)
        volume = _rv(bars, index, config)
        if prior is None or volume is None:
            continue
        level, base = prior
        if (
            bars.close[index] <= level or bars.close[index] <= bars.open[index]
            or volume < rules["breakout_volume"] or base < rules["breakout_min_base_sessions"]
            or bars.close[-1] < level * 0.98
        ):
            continue
        tolerance = chart["level_tolerance_percent"] / 100
        before = bars.body_high[max(0, index - chart["year_sessions"]):index]
        touches = len(ta._swing_points(np.where(before >= level * (1 - 2 * tolerance), before, 0), 5, True))
        gap = (float(bars.open[index]) / float(bars.close[index - 1]) - 1) * 100
        return _signal(bars, index, f"Closed above the 52-week high that stood for {base} sessions", [
            (f"Volume {volume}× average (2× or more)", volume >= 2),
            (f"Resistance held {base} sessions ({rules['strong_base_sessions']} or more)", base >= rules["strong_base_sessions"]),
            ("Resistance was tested more than once", touches >= 2),
            ("Closed near the high of the day", _position(bars, index) >= chart["close_near_high"]),
            ("Broke out with a gap", gap >= chart["gap_min_percent"]),
            ("Rising trend", trend_name(bars) == "Rising"),
        ], level)
    return None


def gap_and_go(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    gaps = ta.find_gaps(
        bars.tail(520), config["technicals"], config["indicators"]["average_volume_period"],
        facts.get("speculative", False),
    )
    recent = [
        gap for gap in gaps
        if gap["direction"] == "up" and gap["score"] >= 3 and not gap["filled"]
        and gap["sessions_ago"] < config["screens"]["signal_lookback_sessions"]
        and gap["type"] != "Exhaustion"
    ]
    if not recent:
        return None
    gap = max(recent, key=lambda item: (item["score"], -item["sessions_ago"]))
    index = len(bars) - 1 - gap["sessions_ago"]
    names = ["With the trend", "Breaks the 52-week high", "Volume well above average", "Closes near the high", "Did not fill the same day"]
    cautions = ["Runaway gaps in speculative stocks often fall back within days"] if gap["type"] == "Runaway" else []
    return _signal(
        bars, index, f"Gap of {gap['size_percent']:+.1f}% that is still open ({gap['type'].lower()})",
        [(name, name in gap["factors"]) for name in names], float(bars.close[index - 1]), cautions,
    )


def flag(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    rules = config["screens"]
    base = ta.consolidation(bars, config["technicals"])
    if base is None or trend_name(bars) != "Rising" or len(bars) < base["sessions"] + 62:
        return None
    start = len(bars) - base["sessions"]
    pole = (float(bars.high[start - 5:start + 1].max()) / float(bars.low[start - 60:start].min()) - 1) * 100
    distance = _below_high(bars, config)
    if pole < rules["flag_pole_percent"] or distance > rules["flag_near_high_percent"]:
        return None
    if not rules["flag_min_sessions"] <= base["sessions"] <= rules["flag_max_sessions"] or (ta.average_range_percent(bars, 21) or 0) < rules["flag_minimum_daily_range"]:
        return None
    if ta.prior_high(bars, len(bars) - 1, config["technicals"]) is None:
        return None
    quiet = base["volume_ratio"]
    return _signal(bars, len(bars) - 1, f"Moved sideways for {base['sessions']} sessions after a {pole:.0f}% advance", [
        ("Volume dried up during the rest", None if quiet is None else quiet < 0.9),
        ("Rest of 15 sessions or longer", base["sessions"] >= 15),
        (f"Within 3% of the 52-week high ({distance:.1f}% below)", distance <= 3),
        ("Narrow range (7% or less)", base["width_percent"] <= 7),
        ("Price holds above SMA50", bool(bars.close[-1] > bars.close[-50:].mean())),
    ], base["top"], ["Not broken out yet: wait for a close above the top of the range"])


def pullback(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    rules, chart = config["screens"], config["technicals"]
    if len(bars) < 270 or trend_name(bars) != "Rising":
        return None
    tolerance = rules["pullback_tolerance_percent"] / 100
    average = ta.sma(bars.close, 50)
    period = config["indicators"]["average_volume_period"]
    quiet = float(bars.volume[-5:].mean()) / max(1.0, float(bars.volume[-period - 5:-5].mean()))
    retrace = ta.fibonacci(bars, [0.5], chart)
    if quiet >= 1 or retrace is None or retrace["trend_cancelled"] or average[-1] <= average[-21]:
        return None
    level = None
    for index in range(len(bars) - 4, max(len(bars) - 31, 253), -1):
        prior = ta.prior_high(bars, index, chart)
        volume = _rv(bars, index, config)
        if prior and prior[1] >= rules["breakout_min_base_sessions"] and bars.close[index] > prior[0] and (volume or 0) >= rules["breakout_volume"]:
            if bars.low[-3:].min() <= prior[0] * (1 + tolerance) and bars.close[-1] >= prior[0] * (1 - tolerance):
                level, headline = prior[0], "Came back to test the price it broke out from"
            break
    if level is None:
        touched = (bars.low[-3:] <= average[-3:] * (1 + tolerance)).any()
        fell_to_it = (bars.close[-15:-3] > average[-15:-3] * 1.03).any()
        if not (touched and fell_to_it and bars.close[-1] >= average[-1] * (1 - tolerance)):
            return None
        level, headline = float(average[-1]), "Pulled back to the 50-day average in a rising trend"
    return _signal(bars, len(bars) - 1, headline, [
        (f"Quiet volume on the way down ({quiet:.2f}× average)", quiet < 0.85),
        (f"Gave back {retrace['retraced_percent']:.0f}% of the advance (38% or less)", retrace["retraced_percent"] <= 38.2),
        ("Last candle closed in its upper half", _position(bars, len(bars) - 1) >= 0.5),
        ("SMA50 and SMA200 both rising", bool(ta.sma(bars.close, 200)[-1] > ta.sma(bars.close, 200)[-21])),
        ("Retest of a real breakout", headline.startswith("Came")),
    ], level)


def golden_cross(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    view = ta.moving_average_view(bars, config["technicals"])
    if view is None or not view["cross"] or view["cross"]["direction"] != "up":
        return None
    index = len(bars) - 1 - view["cross"]["sessions_ago"]
    short = ta.sma(bars.close, 50)
    slope = (short[-1] / short[-21] - 1) * 100
    month = bars.close[-60:-5]
    return _signal(bars, index, "SMA50 crossed above SMA200", [
        (f"Sharp angle: SMA50 rose {slope:.1f}% in a month (4% or more)", bool(slope >= 4)),
        ("Price is above both averages", bool(bars.close[-1] > max(view["sma50"], view["sma200"]))),
        ("Price left its three-month channel", bool(bars.close[-1] > month.max())),
        ("Volume above average this week", bool(bars.volume[-5:].mean() > bars.volume[-68:-5].mean())),
    ], view["sma200"], ["A cross inside a sideways channel has no meaning in the course"])


def _short_factors(facts: dict[str, Any], config: dict[str, Any]) -> list[Factor]:
    rules = config["screens"]
    short, cover, growth = facts.get("short_percent_float"), ta.rounded(facts.get("days_to_cover"), 1), facts.get("short_change_percent")
    return [
        (f"Short interest {short:.1f}% of float ({rules['short_percent_preferred']}% or more)", short >= rules["short_percent_preferred"]),
        (f"Days to cover {'N/A' if cover is None else f'{cover:.1f}'} ({rules['days_to_cover_high']} or more)", _at_least(cover, rules["days_to_cover_high"])),
        ("Short sellers added shares since last month", None if growth is None else growth > 0),
        ("Low float (50M or less)", None if facts.get("float_shares") is None else facts["float_shares"] <= config["criteria"]["float_shares_watch"]),
    ]


def _has_short(facts: dict[str, Any], config: dict[str, Any]) -> bool:
    return (facts.get("short_percent_float") or 0) >= config["screens"]["short_percent_min"]


def _strongest_day(bars: Bars, config: dict[str, Any]) -> tuple[int, float | None]:
    ups = [i for i in _recent(bars, config) if bars.close[i] > bars.close[i - 1]]
    if not ups:
        return len(bars) - 1, None
    best = max(ups, key=lambda i: _rv(bars, i, config) or 0)
    return best, _rv(bars, best, config)


def short_squeeze(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    if not _has_short(facts, config) or len(bars) < 70:
        return None
    distance = _below_high(bars, config)
    month = (float(bars.close[-1]) / float(bars.close[-22]) - 1) * 100
    if distance > config["screens"]["squeeze_near_high_percent"] or month <= 0:
        return None
    index, volume = _strongest_day(bars, config)
    return _signal(bars, index, f"Heavily shorted, up {month:.0f}% in a month and {distance:.1f}% below its high", [
        *_short_factors(facts, config),
        ("Up day on 1.5× volume or more", _at_least(volume, config["screens"]["breakout_volume"]) or False),
        ("Closed at a new 60-session high", bool(bars.close[-1] >= bars.close[-60:].max())),
    ], float(bars.high[-config["technicals"]["year_sessions"]:].max()), ["Never sell short a stock that can squeeze"])


def short_covering(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    if not _has_short(facts, config) or len(bars) < 200:
        return None
    window = bars.tail(config["technicals"]["year_sessions"])
    low_index = int(np.argmin(window.low))
    low = float(window.low[low_index])
    rise = (float(bars.close[-1]) / low - 1) * 100
    since = len(window) - 1 - low_index
    index, volume = _strongest_day(bars, config)
    if not (5 <= rise <= config["screens"]["covering_near_low_percent"]) or since > 40 or (volume or 0) < 1.3:
        return None
    if bars.close[-1] <= bars.close[-20:].mean():
        return None
    return _signal(bars, index, f"Heavily shorted and up {rise:.0f}% from a 52-week low {since} sessions ago", [
        *_short_factors(facts, config),
        ("Up day on 2× volume or more", _at_least(volume, 2) or False),
        ("Closed at a new 20-session high", bool(bars.close[-1] >= bars.close[-20:].max())),
    ], low, ["Usually short sellers taking profit: such moves often fall back"])


def low_float(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    shares, rules = facts.get("float_shares"), config["screens"]
    if shares is None or not 0 < shares <= rules["low_float_shares"] or len(bars) < 65:
        return None
    index, volume = _strongest_day(bars, config)
    if (volume or 0) < 2 or _change(bars, index) < rules["unusual_move_percent"]:
        return None
    history = np.abs(np.diff(bars.close[-252:]) / bars.close[-252:][:-1])
    return _signal(bars, index, f"Float of {shares / 1e6:.1f}M shares, up {_change(bars, index):.0f}% on {volume}× volume", [
        ("Float below 10M shares", shares < config["criteria"]["float_shares_high_risk"]),
        (f"Volume {rules['unusual_volume']}× average or more", volume >= rules["unusual_volume"]),
        ("History of sudden moves (15% days)", bool((history >= 0.15).sum() >= 2)),
        ("Short interest above 10%", None if facts.get("short_percent_float") is None else _has_short(facts, config)),
        ("Closed above SMA50", bool(len(bars) >= 50 and bars.close[-1] > bars.close[-50:].mean())),
    ], float(bars.high[index]), ["Extreme risk: the course allows up to 5% of the portfolio"])


def unusual_volume(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    rules = config["screens"]
    for index in _recent(bars, config):
        volume = _rv(bars, index, config)
        change = _change(bars, index)
        if volume is None or volume < rules["unusual_volume"] or abs(change) < rules["unusual_move_percent"]:
            continue
        start = max(0, index - config["technicals"]["year_sessions"])
        channel = bars.close[max(0, index - 60):index]
        return _signal(bars, index, f"{change:+.1f}% on {volume}× average volume", [
            ("Up day", change > 0),
            ("Highest volume of the year", bool(bars.volume[index] >= bars.volume[start:index].max())),
            ("Left its three-month range", bool(bars.close[index] > channel.max() or bars.close[index] < channel.min())),
            ("Closed near the end of its move", _position(bars, index) >= 0.67 if change > 0 else _position(bars, index) <= 0.33),
        ], float(bars.high[index]), ["Check the news first: a buyout price leaves little room"])
    return None


def new_listing(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    first, rules = facts.get("first_trade_date"), config["identity"]
    if not first or SPAC_NAME.search(facts.get("name") or "") or len(bars) < 2:
        return None
    age = (date.fromisoformat(bars.dates[-1]) - date.fromisoformat(first)).days
    if not 0 <= age <= rules["ipo_days"] or abs((date.fromisoformat(bars.dates[0]) - date.fromisoformat(first)).days) > 7:
        return None
    first_high = float(bars.high[0])
    price = float(bars.close[-1])
    highest = float(bars.high[:-1].max())
    left = rules["lockup_days"] - age
    cautions = []
    if abs(left) <= rules["lockup_window_days"]:
        cautions.append("The usual 180-day lock-up ends about now, which often brings selling")
    index, volume = _strongest_day(bars, config)
    return _signal(bars, len(bars) - 1, f"Listed {age} days ago; first-day high {first_high:.2f}", [
        ("Closed above the first-day high", price > first_high),
        ("At a new high since listing", price > highest),
        ("Price above $10", price > config["criteria"]["price_below_usd"]),
        ("Market value above $1B", _at_least(facts.get("market_cap"), 1e9)),
        ("Up day on 1.5× volume or more", _at_least(volume, 1.5) or False),
    ], first_high if price < first_high else highest, cautions)


def reverse_split(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    for split in reversed(facts.get("splits") or []):
        age = (date.fromisoformat(bars.dates[-1]) - date.fromisoformat(split["date"])).days
        if 0 <= age <= config["identity"]["reverse_split_days"] and 0 < split["ratio"] < 1:
            _index, volume = _strongest_day(bars, config)
            shares = facts.get("float_shares")
            return _signal(bars, len(bars) - 1, f"1-for-{1 / split['ratio']:.0f} reverse split {age} days ago", [
                ("Ratio of 1-for-10 or larger", split["ratio"] <= 0.1),
                ("Float below 10M shares", None if shares is None else shares < config["criteria"]["float_shares_high_risk"]),
                ("Up day on 2× volume or more", _at_least(volume, 2) or False),
                ("Within 30 days of the split", age <= 30),
            ], float(bars.high[-20:].max()), ["Sign of a company in trouble: usually rises sharply, then collapses"])
    return None


def before_earnings(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    upcoming, rules = facts.get("next_earnings"), config["screens"]
    if not upcoming or trend_name(bars) != "Rising":
        return None
    days = (date.fromisoformat(upcoming) - date.fromisoformat(bars.dates[-1])).days
    distance = _below_high(bars, config)
    if not 0 < days <= rules["earnings_days"] or distance > rules["earnings_near_high_percent"]:
        return None
    gaps = ta.find_gaps(bars, config["technicals"], config["indicators"]["average_volume_period"])
    up = sum(gap["direction"] == "up" and gap["size_percent"] >= 5 for gap in gaps)
    growth = facts.get("revenue_growth_percent")
    return _signal(bars, len(bars) - 1, f"Reports in {days} days, {distance:.1f}% below its 52-week high", [
        ("Within 3% of the high", distance <= 3),
        ("Had a 5% gap up in the last year", up > 0),
        ("Revenue growth of 20% or more", _at_least(growth, config["classification"]["growth_revenue_percent"])),
        ("Short interest above 10%", None if facts.get("short_percent_float") is None else _has_short(facts, config)),
    ], float(bars.high[-config["technicals"]["year_sessions"]:].max()), ["The course closes swing trades before a report, or accepts the risk knowingly"])


def halved(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    """A fast fall of about half, down to support that existed before the fall."""
    rules, chart = config["screens"], config["technicals"]
    if len(bars) < chart["minimum_year_sessions"]:
        return None
    year = bars.tail(chart["year_sessions"])
    peak = int(np.argmax(year.high))
    sessions, price = len(year) - 1 - peak, float(bars.close[-1])
    drop = (1 - price / float(year.high[peak])) * 100
    if not 0 < sessions <= rules["halved_max_sessions"] or abs(drop - rules["halved_drop_percent"]) > rules["halved_tolerance_percent"]:
        return None
    # Only swing points from before the peak count, so the fall cannot prove its own support.
    before = bars_until(bars, len(bars) - 1 - sessions)
    reach = rules["halved_support_percent"] / 100
    zones = [
        zone for side in ta.price_levels(before, chart, price).values() for zone in side
        if zone["touches"] >= rules["halved_support_touches"] and price * (1 - reach) <= zone["price"] <= price * (1 + chart["level_tolerance_percent"] / 100)
    ]
    if not zones:
        return None
    zone = max(zones, key=lambda item: item["touches"])
    index = len(bars) - 1
    low_age = index - (index - 9 + int(np.argmin(bars.low[-10:])))
    volume = _rv(bars, index, config)
    return _signal(bars, index, f"Fell {drop:.0f}% in {sessions} sessions, to support near {zone['price']}", [
        (f"Support with 3 touches or more ({zone['touches']})", zone["touches"] >= 3),
        ("No new low in the last 3 sessions", low_age >= 3),
        ("Last candle closed in its upper half", _position(bars, index) >= 0.5),
        ("Volume above average", _at_least(volume, 1)),
    ], zone["price"], ["The trend is broken after a fall this deep. This is an area to study, not an entry"])


def growth_trend(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    growth = facts.get("revenue_growth_percent")
    if growth is None or growth < config["classification"]["growth_revenue_percent"] or trend_name(bars) != "Rising":
        return None
    if (facts.get("market_cap") or 0) < config["screens"]["growth_minimum_market_cap"] or len(bars) < 270:
        return None
    distance, view = _below_high(bars, config), ta.moving_average_view(bars, config["technicals"])
    beta, pays = facts.get("beta"), facts.get("dividend_yield")
    return _signal(bars, len(bars) - 1, f"Revenue up {growth:.0f}% from a year ago, in a rising trend", [
        ("Within 10% of the 52-week high", distance <= 10),
        ("Rides on SMA50", bool(view and view["riding_sma50"])),
        ("SMA50 and SMA200 move apart", bool(view and view["tracks"].startswith("moving apart"))),
        ("Beta above 1", None if beta is None else beta > 1),
        ("Pays no dividend", None if pays is None else pays == 0),
    ], view["sma50"] if view else None)


SCREENS: tuple[Screen, ...] = (
    Screen("breakout", "Breakout at a 52-Week High", "Setups", "Lessons 3, 4 and 7",
           "A close above the yearly high, with volume behind it.",
           "Close above the highest price of the last 52 weeks, on 1.5× volume or more, after that high held for at least 10 sessions.",
           "sh_avgvol_o200,sh_relvol_o1.5,ta_highlow52w_nh", breakout),
    Screen("gap", "Gap and Go", "Setups", "Lessons 12 and 19",
           "A gap up in the direction of the trend that did not close.",
           "Gap of 3% or more that is still open and meets at least 3 of the 5 course factors.",
           "sh_avgvol_o200,sh_relvol_o1.5,ta_gap_u3", gap_and_go),
    Screen("flag", "Flag Near the High", "Setups", "Lesson 6",
           "Trend plus consolidation. The breakout has not happened yet.",
           "Rising trend, an advance of 15% or more, then a sideways range of up to 10%, for 8 to 40 sessions, close to the 52-week high.",
           "sh_avgvol_o200,ta_highlow52w_b0to10h,ta_sma200_pa,ta_sma50_pa", flag),
    Screen("pullback", "Pullback and Retest", "Setups", "Lessons 4 and 7",
           "A quiet return to the 50-day average or to the breakout price.",
           "Rising trend, less than half of the advance given back, on volume below average.",
           "sh_avgvol_o200,ta_sma200_pa,ta_sma50_pa", pullback),
    Screen("golden-cross", "SMA50 Crosses SMA200", "Setups", "Lesson 7",
           "A possible change of trend, strongest when the price leaves a channel.",
           "The 50-day average crossed above the 200-day average in the last 10 sessions.",
           "sh_avgvol_o200,ta_sma50_cross200a", golden_cross),
    Screen("squeeze", "Short Squeeze Candidates", "Short Sellers", "Lessons 8 and 9",
           "Many short sellers in a stock that rises toward its high.",
           "Short interest of 10% of float or more, up over the month, within 12% of the 52-week high.",
           "sh_avgvol_o200,sh_short_o10,ta_highlow52w_b0to10h", short_squeeze),
    Screen("covering", "Short Sellers Taking Profit", "Short Sellers", "Lessons 8 and 9",
           "A bounce from the lows in a heavily shorted stock.",
           "Short interest of 10% or more, 5–35% above a recent 52-week low, with an up day on rising volume.",
           "sh_avgvol_o200,sh_short_o10,sh_relvol_o1.5", short_covering),
    Screen("low-float", "Low Float on the Move", "Speculative", "Lessons 1 and 13",
           "Few shares to trade, so every move is stronger.",
           "Float of 20M shares or less, with a day of +5% on 2× volume or more.",
           "sh_avgvol_o200,sh_float_u20,sh_relvol_o2,ta_change_u5", low_float),
    Screen("unusual-volume", "Buzz: Unusual Volume", "Speculative", "Lessons 1 and 12",
           "Volume and price cannot be hidden. Both moved at once.",
           "Volume of 3× average or more with a move of 5% or more, up or down.",
           "sh_avgvol_o200,sh_relvol_o3", unusual_volume),
    Screen("ipo", "New Listings", "Speculative", "Lessons 13 and 18",
           "Listed less than a year ago. Entry is above the first-day high.",
           "First traded in the last 365 days, without blank-check companies. Spin-offs and relistings can appear too.",
           "sh_avgvol_o200,ipodate_prevyear", new_listing),
    Screen("reverse-split", "Reverse Splits", "Speculative", "Lessons 12 and 13",
           "The float shrinks and speculators arrive.",
           "Reverse split in the last 60 days.",
           "", reverse_split),
    Screen("halved", "Fast Fall to Support", "Speculative", "Group chat",
           "Lost about half its price quickly and reached old support.",
           "43–57% below a 52-week high set in the last 63 sessions, close to support that was touched at least twice before the fall.",
           "sh_avgvol_o200,ta_highlow52w_b40h", halved),
    Screen("earnings", "Strong Before Earnings", "Prepare", "Lesson 12",
           "Rising stocks that report soon. Prepare the list ahead of time.",
           "Report within 14 days, rising trend, within 10% of the 52-week high.",
           "sh_avgvol_o200,ta_highlow52w_b0to10h,earningsdate_nextdays5", before_earnings),
    Screen("growth", "Growth in a Rising Trend", "Prepare", "Lesson 9",
           "Growth companies whose chart tells the same story.",
           "Quarterly revenue up 20% or more, market value above $2B, price above SMA50 and SMA50 above SMA200.",
           "sh_avgvol_o200,cap_midover,fa_salesqoq_o20,ta_sma200_pa,ta_sma50_pa", growth_trend),
)


def detect_setups(bars: Bars, facts: dict[str, Any], config: dict[str, Any]) -> list[dict[str, Any]]:
    if len(bars) < 2:
        return []
    results = []
    for screen in SCREENS:
        match = screen.detect(bars, facts, config)
        if match:
            results.append({"id": screen.id, "title": screen.title, "group": screen.group, "lesson": screen.lesson, **match})
    return results
