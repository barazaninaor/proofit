"""Chart rules from the swing course, calculated on completed candles only.

Every function is pure: it receives candles and settings, and returns None when
the history is too short. Nothing here predicts a price.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

Settings = dict[str, Any]


@dataclass(frozen=True)
class Bars:
    dates: list[str]
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray

    def __len__(self) -> int:
        return len(self.dates)

    @property
    def body_high(self) -> np.ndarray:
        return np.maximum(self.open, self.close)

    @property
    def body_low(self) -> np.ndarray:
        return np.minimum(self.open, self.close)

    def tail(self, count: int) -> Bars:
        return Bars(
            self.dates[-count:], self.open[-count:], self.high[-count:],
            self.low[-count:], self.close[-count:], self.volume[-count:],
        )


def bars_from_history(history: list[dict[str, Any]]) -> Bars:
    rows = [
        row for row in history
        if all(row.get(key) is not None and row[key] > 0 for key in ("open", "high", "low", "close"))
    ]

    def column(name: str) -> np.ndarray:
        return np.array([float(row.get(name) or 0) for row in rows], dtype="float64")

    return Bars(
        [str(row["date"]) for row in rows],
        column("open"), column("high"), column("low"), column("close"), column("volume"),
    )


def rounded(value: float | None, digits: int = 2) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), digits)


def percent_change(new: float, old: float) -> float | None:
    return rounded((new / old - 1) * 100) if old else None


def sma(values: np.ndarray, period: int) -> np.ndarray:
    result = np.full(len(values), np.nan)
    if len(values) >= period:
        totals = np.cumsum(np.insert(values, 0, 0.0))
        result[period - 1:] = (totals[period:] - totals[:-period]) / period
    return result


def relative_volume(bars: Bars, index: int, period: int) -> float | None:
    """Volume of one session against the average of the sessions before it."""
    index = index % len(bars)
    if index < period:
        return None
    average = float(bars.volume[index - period:index].mean())
    return rounded(float(bars.volume[index]) / average) if average > 0 else None


def average_true_range(bars: Bars, period: int) -> float | None:
    """The usual ATR (as Finviz shows it), including gaps between sessions."""
    if len(bars) <= period:
        return None
    previous = bars.close[-period - 1:-1]
    high, low = bars.high[-period:], bars.low[-period:]
    ranges = np.maximum.reduce([high - low, np.abs(high - previous), np.abs(low - previous)])
    return rounded(float(ranges.mean()), 4)


def average_range_percent(bars: Bars, sessions: int) -> float | None:
    """Average daily high-low range, the "volatility" row of the course sheet."""
    if len(bars) < sessions:
        return None
    part = bars.tail(sessions)
    return rounded(float(((part.high - part.low) / part.low).mean() * 100))


def prior_high(bars: Bars, index: int, settings: Settings) -> tuple[float, int] | None:
    """Highest high of the year before a session, and how many sessions it held.

    The count starts when the price first came close to that high, because a
    resistance that is touched again and again is still the same resistance.
    """
    start = max(0, index - settings["year_sessions"])
    if index - start < settings["minimum_year_sessions"]:
        return None
    window = bars.high[start:index]
    level = float(window.max())
    first = int(np.argmax(window >= level * (1 - settings["level_tolerance_percent"] / 100)))
    return level, len(window) - first


def candle(bars: Bars, settings: Settings) -> dict[str, Any] | None:
    if not len(bars):
        return None
    opened, high, low, close = (float(x[-1]) for x in (bars.open, bars.high, bars.low, bars.close))
    spread = high - low
    if spread <= 0:
        return None
    body = abs(close - opened)
    upper, lower = high - max(opened, close), min(opened, close) - low
    wick = settings["hammer_wick_ratio"]
    if body / spread <= settings["doji_body_ratio"]:
        name, meaning = "Doji", "Balance between buyers and sellers"
    elif lower >= wick * body and upper <= body:
        name, meaning = "Hammer", "Strength: sellers pushed down and buyers took it back"
    elif upper >= wick * body and lower <= body:
        name, meaning = "Inverted hammer", "Weakness: buyers could not hold the high"
    elif body / spread >= settings["full_body_ratio"]:
        name = "Full candle"
        meaning = "Buyers were in control to the close" if close > opened else "Sellers were in control to the close"
    else:
        name, meaning = "Regular candle", "No clear message on its own"
    return {
        "date": bars.dates[-1],
        "name": name,
        "color": "green" if close >= opened else "red",
        "meaning": meaning,
        "close_position": rounded((close - low) / spread),
        "range_percent": rounded(spread / low * 100),
    }


def find_gaps(
    bars: Bars, settings: Settings, volume_period: int, speculative: bool = False
) -> list[dict[str, Any]]:
    """Gaps between a close and the next open, graded by the course checklist.

    Course definition: a runaway gap is a violent gap in a speculative stock and
    does not have to come in the middle of a trend, unlike the textbook meaning.
    """
    average50, average200 = sma(bars.close, 50), sma(bars.close, 200)
    found: list[dict[str, Any]] = []
    for index in range(max(1, len(bars) - settings["gap_lookback_sessions"]), len(bars)):
        previous = float(bars.close[index - 1])
        size = (float(bars.open[index]) / previous - 1) * 100
        if abs(size) < settings["gap_min_percent"]:
            continue
        up = size > 0
        close, opened = float(bars.close[index]), float(bars.open[index])
        high, low = float(bars.high[index]), float(bars.low[index])
        position = (close - low) / (high - low) if high > low else 0.5
        volume = relative_volume(bars, index, volume_period)
        short, long = average50[index - 1], average200[index - 1]
        trend = None
        if math.isfinite(short) and math.isfinite(long):
            trend = "Rising" if previous > short > long else "Falling" if previous < short < long else "Mixed"
        start = max(0, index - settings["year_sessions"])
        enough = index - start >= settings["minimum_year_sessions"]
        breaks = enough and (
            close > bars.high[start:index].max() if up else close < bars.low[start:index].min()
        )
        extreme = enough and (
            close > bars.high[:index].max() if up else close < bars.low[:index].min()
        )
        month_ago = float(bars.close[max(0, index - 21)])
        advance = (previous / month_ago - 1) * 100
        with_trend = trend == ("Rising" if up else "Falling")
        climax = (
            up and close < opened and advance >= settings["climax_advance_percent"]
            and bars.volume[index] >= bars.volume[start:index].max()
        )
        if climax:
            kind = "Exhaustion"
        elif speculative and abs(size) >= settings["runaway_gap_percent"]:
            kind = "Runaway"
        elif breaks:
            kind = "Breakaway"
        elif with_trend:
            kind = "With the trend"
        elif trend in ("Rising", "Falling"):
            kind = "Against the trend"
        else:
            kind = "No clear trend"
        threshold = settings["close_near_high"]
        factors = {
            "With the trend": with_trend,
            "Breaks the 52-week high" if up else "Breaks the 52-week low": bool(breaks),
            "Volume well above average": volume is not None and volume >= settings["gap_strong_volume"],
            "Closes near the high" if up else "Closes near the low": position >= threshold if up else position <= 1 - threshold,
            "Did not fill the same day": low > previous if up else high < previous,
        }
        after = slice(index, None)
        filled = bool((bars.low[after] <= previous).any() if up else (bars.high[after] >= previous).any())
        found.append({
            "date": bars.dates[index],
            "sessions_ago": len(bars) - 1 - index,
            "direction": "up" if up else "down",
            "size_percent": rounded(size),
            "relative_volume": volume,
            "type": kind,
            "all_time": bool(extreme),
            "filled": filled,
            "score": sum(factors.values()),
            "score_of": len(factors),
            "factors": [name for name, met in factors.items() if met],
        })
    return found


def _swing_points(values: np.ndarray, window: int, high: bool) -> list[int]:
    points = []
    for index in range(window, len(values) - window):
        part = values[index - window:index + window + 1]
        if values[index] == (part.max() if high else part.min()):
            if not points or index - points[-1] > window:
                points.append(index)
    return points


def price_levels(bars: Bars, settings: Settings, price: float | None = None) -> dict[str, list[dict[str, Any]]]:
    """Support and resistance zones from candle bodies, with their touches."""
    part = bars.tail(settings["level_lookback_sessions"])
    window = settings["swing_window"]
    if len(part) < window * 2 + 2:
        return {"support": [], "resistance": []}
    points = [(float(part.body_high[i]), i) for i in _swing_points(part.body_high, window, True)]
    points += [(float(part.body_low[i]), i) for i in _swing_points(part.body_low, window, False)]
    points.sort()
    tolerance = settings["level_tolerance_percent"] / 100
    groups: list[list[tuple[float, int]]] = []
    for point in points:
        if groups and point[0] <= groups[-1][0][0] * (1 + tolerance):
            groups[-1].append(point)
        else:
            groups.append([point])
    price = float(part.close[-1]) if price is None else price
    zones = []
    for group in groups:
        indexes = [index for _price, index in group]
        zones.append({
            "price": rounded(sum(value for value, _index in group) / len(group)),
            "touches": len(group),
            "first": part.dates[min(indexes)],
            "last": part.dates[max(indexes)],
            "sessions": max(indexes) - min(indexes),
        })
    support = sorted((z for z in zones if z["price"] < price * 0.995), key=lambda z: -z["price"])
    resistance = sorted((z for z in zones if z["price"] > price * 1.005), key=lambda z: z["price"])
    return {"support": support[:4], "resistance": resistance[:4]}


def swing_structure(bars: Bars, settings: Settings) -> dict[str, Any] | None:
    """Course trend definition: each swing high and low is above (below) the last."""
    window = settings["swing_window"]
    highs = _swing_points(bars.body_high, window, True)[-2:]
    lows = _swing_points(bars.body_low, window, False)[-2:]
    if len(highs) < 2 or len(lows) < 2:
        return None
    higher_high = bars.body_high[highs[1]] > bars.body_high[highs[0]]
    higher_low = bars.body_low[lows[1]] > bars.body_low[lows[0]]
    name = "Rising" if higher_high and higher_low else "Falling" if not higher_high and not higher_low else "Sideways"
    return {"trend": name, "higher_high": bool(higher_high), "higher_low": bool(higher_low)}


def trend_line(weekly: Bars, settings: Settings, years: int = 3) -> dict[str, Any] | None:
    """Rising line through weekly body lows with the most touches."""
    part = weekly.tail(52 * years)
    lows = _swing_points(part.body_low, 3, False)
    tolerance = settings["level_tolerance_percent"] / 100
    best: tuple[int, int, float, float, int] | None = None
    for left_index, left in enumerate(lows):
        for right in lows[left_index + 1:]:
            slope = (part.body_low[right] - part.body_low[left]) / (right - left)
            if slope <= 0 or right - left < 8:
                continue
            base = part.body_low[left] - slope * left
            between = np.arange(left, right + 1)
            if (part.close[between] < (base + slope * between) * (1 - 1.5 * tolerance)).any():
                continue
            touches = sum(
                abs(part.body_low[i] / (base + slope * i) - 1) <= tolerance for i in lows if i >= left
            )
            candidate = (int(touches), right - left, float(slope), float(base), left)
            if best is None or candidate[:2] > best[:2]:
                best = candidate
    if best is None:
        return None
    touches, _length, slope, base, start = best
    now = base + slope * (len(part) - 1)
    if now <= 0:
        return None
    return {
        "price": rounded(now),
        "touches": touches,
        "since": part.dates[start],
        "distance_percent": percent_change(float(part.close[-1]), now),
        "yearly_slope_percent": rounded(slope * 52 / now * 100),
    }


def consolidation(bars: Bars, settings: Settings, end: int | None = None) -> dict[str, Any] | None:
    """Longest sideways stretch that ends at the last session (or at `end`)."""
    stop = len(bars) if end is None else end
    top = bottom = None
    length = 0
    for index in range(stop - 1, max(-1, stop - 1 - settings["consolidation_max_sessions"]), -1):
        high, low = float(bars.body_high[index]), float(bars.body_low[index])
        new_top = high if top is None else max(top, high)
        new_bottom = low if bottom is None else min(bottom, low)
        if (new_top / new_bottom - 1) * 100 > settings["consolidation_width_percent"]:
            break
        top, bottom, length = new_top, new_bottom, length + 1
    if length < settings["consolidation_min_sessions"] or top is None or bottom is None:
        return None
    before = bars.volume[max(0, stop - length - 63):stop - length]
    inside = bars.volume[stop - length:stop]
    ratio = float(inside.mean() / before.mean()) if len(before) >= 20 and before.mean() > 0 else None
    return {
        "sessions": length,
        "top": rounded(top),
        "bottom": rounded(bottom),
        "width_percent": rounded((top / bottom - 1) * 100),
        "volume_ratio": rounded(ratio),
    }


def moving_average_view(bars: Bars, settings: Settings) -> dict[str, Any] | None:
    if len(bars) < 201 + settings["tracks_lookback_sessions"]:
        return None
    short, long = sma(bars.close, 50), sma(bars.close, 200)
    difference = short - long
    crossed = None
    for back in range(0, settings["cross_lookback_sessions"]):
        index = len(bars) - 1 - back
        if difference[index] > 0 >= difference[index - 1]:
            crossed = {"direction": "up", "date": bars.dates[index], "sessions_ago": back}
        elif difference[index] < 0 <= difference[index - 1]:
            crossed = {"direction": "down", "date": bars.dates[index], "sessions_ago": back}
        if crossed:
            break
    back = settings["tracks_lookback_sessions"]
    now, then = abs(difference[-1] / long[-1]), abs(difference[-1 - back] / long[-1 - back])
    tracks = "moving apart (trend gets stronger)" if now > then * 1.1 else (
        "moving together (trend gets weaker)" if now < then * 0.9 else "parallel (trend continues)"
    )
    recent = slice(-60, None)
    riding = bool((bars.close[recent] >= short[recent] * 0.98).mean() >= 0.95 and short[-1] > short[-60])
    return {
        "sma50": rounded(short[-1]),
        "sma200": rounded(long[-1]),
        "from_sma50_percent": percent_change(float(bars.close[-1]), float(short[-1])),
        "from_sma200_percent": percent_change(float(bars.close[-1]), float(long[-1])),
        "sma50_slope_percent": percent_change(float(short[-1]), float(short[-1 - back])),
        "cross": crossed,
        "tracks": tracks,
        "riding_sma50": riding,
    }


def fibonacci(bars: Bars, ratios: list[float], settings: Settings) -> dict[str, Any] | None:
    """Retracement of the main advance of the last year: its low to its high."""
    part = bars.tail(settings["year_sessions"])
    if len(part) < 40:
        return None
    top = int(np.argmax(part.high))
    if top < 5:
        return None
    bottom = int(np.argmin(part.low[:top + 1]))
    high, low = float(part.high[top]), float(part.low[bottom])
    if high <= low:
        return None
    spread = high - low
    retraced = (high - float(part.close[-1])) / spread
    return {
        "low": rounded(low), "low_date": part.dates[bottom],
        "high": rounded(high), "high_date": part.dates[top],
        "retraced_percent": rounded(retraced * 100, 1),
        "trend_cancelled": retraced > settings["fibonacci_trend_break"],
        "levels": [{"ratio": r, "price": rounded(high - spread * r)} for r in ratios],
        "extensions": [{"ratio": r, "price": rounded(low + spread * r)} for r in settings["fibonacci_extensions"]],
    }


def round_numbers(price: float) -> dict[str, float] | None:
    """Nearest round prices; the step grows with the price of the stock."""
    if price <= 0:
        return None
    step = next(s for limit, s in ((5, 1), (25, 5), (100, 10), (250, 25), (1000, 50), (math.inf, 100)) if price < limit)
    below = math.floor(price / step) * step
    if below == price:
        below -= step
    return {"below": float(below), "above": float(math.floor(price / step) * step + step)}
