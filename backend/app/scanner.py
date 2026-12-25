"""Daily market scan that fills the course watchlists.

Two passes keep the load on Yahoo small: quotes for the whole US market pick
possible candidates, then candles are read only for those and the course rules
decide.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from statistics import median
from threading import Lock, Thread
from typing import Any
from urllib.parse import quote

from .cache import CacheStore
from .identity import identity
from .market_data import MarketDataSource, market_is_open
from .screener import add_candles, add_details, home_picks, quote_row, save_table
from .setups import SCREENS, detect_setups
from .technicals import average_range_percent, bars_from_history, percent_change, relative_volume, rounded

LOGGER = logging.getLogger(__name__)


def screen_catalog() -> list[dict[str, Any]]:
    return [
        {
            "id": screen.id, "title": screen.title, "group": screen.group, "lesson": screen.lesson,
            "summary": screen.summary, "rule": screen.rule,
            "finviz_url": f"https://finviz.com/screener.ashx?v=211&f={quote(screen.finviz, safe=',.')}&ft=4" if screen.finviz else None,
        }
        for screen in SCREENS
    ]


def candidate_priority(stock: dict[str, Any], shorted: set[str], growing: set[str], today: date, config: dict[str, Any]) -> int:
    """0 means the quote already rules out every screen."""
    rules = config["screens"]
    price, high, low = stock["price"], stock["year_high"], stock["year_low"]
    short, long = stock["sma50"], stock["sma200"]
    volume = (stock["volume"] or 0) / stock["average_volume"] if stock["average_volume"] else 0
    move = abs(stock["change_percent"] or 0)
    below_high = (1 - price / high) * 100 if high else 100
    rising = bool(short and long and price > short > long)
    symbol = stock["symbol"]
    listed = stock["first_trade_date"]
    score = 0
    if listed and (today - date.fromisoformat(listed)).days <= config["identity"]["ipo_days"]:
        score += 4
    if below_high <= 4:
        score += 3
    if volume >= rules["unusual_volume"] or (volume >= 1.5 and move >= rules["unusual_move_percent"]):
        score += 4
    if symbol in shorted and (below_high <= rules["squeeze_near_high_percent"] or (low and (price / low - 1) * 100 <= rules["covering_near_low_percent"])):
        score += 3
    if short and long and price > long and 0 < short / long - 1 < 0.02:
        score += 2
    if rising and (below_high <= rules["flag_near_high_percent"] or abs(price / short - 1) <= 0.03):
        score += 1
    if rising and symbol in growing and (stock["market_cap"] or 0) >= rules["growth_minimum_market_cap"]:
        score += 1
    if abs(below_high - rules["halved_drop_percent"]) <= rules["halved_tolerance_percent"]:
        score += 2
    # Recent movers and reverse splits hide among small share counts.
    if (stock["shares_outstanding"] or 1e12) <= rules["low_float_shares"] and (stock["market_cap"] or 0) < 1e9:
        score += 2
    return score


class DailyScanner:
    def __init__(self, cache: CacheStore, source: MarketDataSource, config: dict[str, Any]) -> None:
        self.cache = cache
        self.source = source
        self.config = config
        self._lock = Lock()
        self._lists: tuple[Any, dict[str, Any]] | None = None
        self._state: dict[str, Any] = {"running": False, "step": None, "progress": 0, "error": None, "finished_at": None}

    def saved_lists(self, sessions: list[str]) -> dict[str, Any]:
        """Kept in memory, because the lists change only when a scan finishes."""
        key = (tuple(sessions), self._state["finished_at"])
        if self._lists is None or self._lists[0] != key:
            self._lists = (key, _build_lists(self.cache, sessions, self.config))
        return self._lists[1]

    @property
    def state(self) -> dict[str, Any]:
        return dict(self._state)

    def start(self) -> bool:
        """Start a scan in the background unless one is already running."""
        if not self._lock.acquire(blocking=False):
            return False
        self._state.update(running=True, step="Checking the last session", progress=0, error=None)
        Thread(target=self._run_locked, name="daily-scan", daemon=True).start()
        return True

    def start_if_due(self) -> str:
        """Scan once for each completed session, and never on half-finished candles."""
        if self._state["running"]:
            return "running"
        if market_is_open():
            return "market_open"
        finished = self._state["finished_at"]
        pause = timedelta(minutes=self.config["screens"]["minimum_refresh_minutes"])
        if finished and datetime.now(timezone.utc) - datetime.fromisoformat(finished) < pause:
            return "recent"
        latest = self.cache.get_screen_sessions(1)
        if latest and latest[0] == self.source.last_session():
            # Another computer may have saved the session after a failed try here.
            self._state["error"] = None
            return "current"
        return "started" if self.start() else "running"

    def _run_locked(self) -> None:
        try:
            self.run()
        except Exception as error:
            LOGGER.exception("The daily scan failed.")
            self._state["error"] = f"The scan did not finish: {error}"
        finally:
            self._state.update(running=False, step=None, finished_at=datetime.now(timezone.utc).isoformat())
            self._lock.release()

    def _progress(self, step: str, percent: float) -> None:
        self._state.update(step=step, progress=round(percent))

    def run(self) -> dict[str, Any]:
        rules = self.config["screens"]
        session = self.source.last_session()
        self._progress("Reading quotes for the US market", 3)
        universe = self.source.universe()
        self._progress("Reading short interest and growth", 12)
        shorted = self.source.symbols_where("short_percentage_of_float.value", rules["short_percent_min"])
        very_shorted = self.source.symbols_where("short_percentage_of_float.value", rules["short_percent_preferred"])
        growing = self.source.symbols_where("quarterlyrevenuegrowth.quarterly", self.config["classification"]["growth_revenue_percent"])
        today = date.fromisoformat(session)
        ranked = sorted(
            ((candidate_priority(stock, shorted, growing, today, self.config), symbol) for symbol, stock in universe.items()),
            key=lambda item: (-item[0], -(universe[item[1]]["market_cap"] or 0)),
        )
        eligible = [symbol for score, symbol in ranked if score]
        candidates = eligible[:rules["maximum_candidates"]]

        table = {symbol: quote_row(stock, session) for symbol, stock in universe.items()}
        for symbol, line in table.items():
            line["short_at_least"] = rules["short_percent_preferred"] if symbol in very_shorted else rules["short_percent_min"] if symbol in shorted else None
            line["growing"] = symbol in growing

        details: dict[str, dict[str, Any]] = {}
        matches: dict[str, list[dict[str, Any]]] = {screen.id: [] for screen in SCREENS}
        pending: list[tuple[str, Any, list[dict[str, Any]]]] = []
        read = 0
        for symbol, history, splits in self.source.histories(candidates):
            bars = bars_from_history(history)
            read += 1
            self._progress(f"Reading candles: {read} of {len(candidates)}", 15 + 55 * read / max(1, len(candidates)))
            if len(bars) < 2 or bars.dates[-1] != session:
                continue
            add_candles(table[symbol], bars, self.config["indicators"]["average_volume_period"])
            # First pass: assume the best for facts that need one more request per stock.
            optimistic = self._facts(universe[symbol], {}, splits, bars) | {
                "short_percent_float": 100.0 if symbol in shorted else None,
                "float_shares": min(universe[symbol]["shares_outstanding"] or 1e12, rules["low_float_shares"]) if (universe[symbol]["shares_outstanding"] or 1e12) <= 60e6 else None,
                "revenue_growth_percent": 100.0 if symbol in growing else None,
            }
            if detect_setups(bars, optimistic, self.config):
                pending.append((symbol, bars, splits))

        if read < len(candidates) * rules["minimum_candles_share"]:
            # Saving now would show an incomplete day as if few stocks had passed.
            raise RuntimeError(f"Yahoo Finance sent candles for only {read} of {len(candidates)} stocks. The next check tries again.")
        self._progress("Reading float and short interest", 72)
        with ThreadPoolExecutor(max_workers=4) as pool:
            for count, (symbol, found) in enumerate(pool.map(self._safe_details, [item[0] for item in pending]), 1):
                details[symbol] = found
                self._progress(f"Reading float and short interest: {count} of {len(pending)}", 72 + 23 * count / max(1, len(pending)))

        for symbol, bars, splits in pending:
            facts = self._facts(universe[symbol], details[symbol], splits, bars)
            profile = identity(facts, self.config)
            facts["speculative"] = profile["speculative"]
            add_details(table[symbol], facts)
            for setup in detect_setups(bars, facts, self.config):
                table[symbol]["setups"].append([setup["id"], setup["sessions_ago"]])
                matches[setup["id"]].append(self._row(facts, profile, setup, bars))

        for screen_id, rows in matches.items():
            rows.sort(key=lambda row: (-row["score"], row["sessions_ago"], -(row["relative_volume"] or 0)))
            counted = len(rows)
            self.cache.save_screen(session, screen_id, {"count": counted, "matches": rows[:rules["matches_per_screen"]]})
        save_table(self.cache, session, list(table.values()), read)
        volumes = [s["volume"] / s["average_volume"] for s in universe.values() if s["volume"] is not None and s["average_volume"]]
        summary = {
            "session": session,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "stocks_checked": len(universe),
            "candidates": len(candidates),
            "candidates_left_out": len(eligible) - len(candidates),
            "candles_read": read,
            "details_missing": sum(not found for found in details.values()),
            "median_relative_volume": rounded(median(volumes)) if volumes else None,
        }
        # The summary is written last, so a session counts as done only when every screen is saved.
        self.cache.save_screen(session, "_summary", summary)
        self.cache.prune_screens(rules["keep_sessions"])
        self._progress("Done", 100)
        return summary

    def _safe_details(self, symbol: str) -> tuple[str, dict[str, Any]]:
        try:
            return symbol, self.source.details(symbol)
        except Exception as error:
            LOGGER.warning("Details for %s are unavailable: %s", symbol, error)
            return symbol, {}

    def _facts(self, quote_data: dict[str, Any], details: dict[str, Any], splits: list[dict[str, Any]], bars: Any) -> dict[str, Any]:
        cutoff = date.fromisoformat(bars.dates[-1]) - timedelta(days=self.config["identity"]["reverse_split_days"])
        year = bars.tail(self.config["technicals"]["year_sessions"])
        return {
            **quote_data, **details, "splits": splits, "as_of": bars.dates[-1],
            "price": float(bars.close[-1]),
            "year_range_ratio": rounded(float(year.high.max() / year.low.min())),
            "volatility_month": average_range_percent(bars, 21),
            "recent_reverse_split": any(s["ratio"] < 1 and date.fromisoformat(s["date"]) >= cutoff for s in splits),
        }

    def _row(self, facts: dict[str, Any], profile: dict[str, Any], setup: dict[str, Any], bars: Any) -> dict[str, Any]:
        index = len(bars) - 1 - setup["sessions_ago"]
        close = float(bars.close[-1])
        high = float(bars.high[-self.config["technicals"]["year_sessions"]:].max())

        def performance(sessions: int) -> float | None:
            return percent_change(close, float(bars.close[-sessions - 1])) if len(bars) > sessions else None

        return {
            "symbol": facts["symbol"], "name": facts["name"], "sector": facts["sector"],
            "industry": facts.get("industry"), "price": rounded(close),
            "change_percent": performance(1),
            "relative_volume": relative_volume(bars, index, self.config["indicators"]["average_volume_period"]),
            "average_volume": facts["average_volume"], "market_cap": facts["market_cap"],
            "float_shares": facts.get("float_shares"), "short_percent_float": facts.get("short_percent_float"),
            "days_to_cover": facts.get("days_to_cover"), "next_earnings": facts.get("next_earnings"),
            "first_trade_date": facts.get("first_trade_date"),
            "month_percent": performance(21), "below_high_percent": rounded((1 - close / high) * 100),
            "identity": profile["level"], "identity_factors": profile["factors"],
            "spark": [rounded(float(value)) for value in bars.close[-60:]],
            **{key: setup[key] for key in ("signal_date", "sessions_ago", "headline", "level", "factors", "score", "cautions")},
        }


def ideas_response(cache: CacheStore, scanner: DailyScanner) -> dict[str, Any]:
    """The last finished lists, with how long each stock has been on each list."""
    sessions = cache.get_screen_sessions(scanner.config["screens"]["streak_sessions"])
    saved = scanner.saved_lists(sessions)
    return {**saved, "scan": scanner.state, "market_open": market_is_open()}


def _build_lists(cache: CacheStore, sessions: list[str], config: dict[str, Any]) -> dict[str, Any]:
    screens = screen_catalog()
    if not sessions:
        return {"session": None, "summary": None, "screens": [{**screen, "count": 0, "matches": []} for screen in screens], "picks": []}
    stored = cache.get_screens(sessions)
    latest = stored[sessions[0]]
    for screen in screens:
        saved = latest.get(screen["id"]) or {"count": 0, "matches": []}
        members = [{row["symbol"] for row in (stored[s].get(screen["id"]) or {"matches": []})["matches"]} for s in sessions]
        for row in saved["matches"]:
            row["sessions_on_list"] = next((i for i, names in enumerate(members) if row["symbol"] not in names), len(members))
            # On the very first scan everything would be new, which says nothing.
            row["is_new"] = row["sessions_on_list"] == 1 and len(sessions) > 1
        screen.update(saved)
    return {"session": sessions[0], "summary": latest.get("_summary"), "screens": screens, "picks": home_picks(screens, config)}
