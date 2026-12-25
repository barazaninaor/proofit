from __future__ import annotations

import asyncio
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

import yaml
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field

from .auth import Auth, bearer_token, client_address
from .cache import CacheStore, PostgresCache, SQLiteCache
from .course_card import build_course_card
from .finviz import FinvizProvider, FinvizProviderError, company_facts
from .fmp import FMPProvider
from .gemini_analysis import (
    CourseMaterialError,
    GeminiAnalysisError,
    GeminiNotConfigured,
    gemini_configuration,
    generate_stock_analysis,
)
from .market_data import MarketDataSource
from .prospect import build_prospect
from .provider import NEW_YORK, DataProviderError, YFinanceProvider
from .roic import ROICProvider, ROICProviderError, ROICTickerNotFound
from .rules import analyze_stock, complete_weekly_candles, matches_screener, peer_comparison
from .scanner import DailyScanner, ideas_response
from .universe import sync_sp500_if_due
from .user_data import UserData

LOGGER = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env", override=False)
CONFIG_PATH = ROOT / "backend" / "config" / "rules.yaml"
with CONFIG_PATH.open(encoding="utf-8") as file:
    CONFIG: dict[str, Any] = yaml.safe_load(file)

database_url = os.getenv("DATABASE_URL", "").strip()
cache: CacheStore = (
    PostgresCache(database_url)
    if database_url
    else SQLiteCache(ROOT / "backend" / "data" / "market_cache.sqlite3")
)
auth = Auth(cache)
user_data = UserData(auth)
provider = YFinanceProvider(
    cache,
    stock_ttl=int(CONFIG["cache"]["stock_seconds"]),
    symbols_ttl=int(CONFIG["cache"]["symbols_seconds"]),
    fallback_symbols_ttl=int(CONFIG["cache"]["fallback_symbols_seconds"]),
    benchmark_history_ttl=int(CONFIG["cache"]["benchmark_history_seconds"]),
    financials_ttl=int(CONFIG["cache"]["financials_seconds"]),
    financials_fallback_ttl=int(CONFIG["cache"]["financials_fallback_seconds"]),
)
finviz_provider = FinvizProvider(
    cache,
    peer_ttl_seconds=int(CONFIG["cache"]["peer_seconds"]),
)
# Render sets RENDER. The FMP terms forbid showing the data on the public site.
fmp_provider = FMPProvider(
    cache if isinstance(cache, SQLiteCache) else SQLiteCache(ROOT / "backend" / "data" / "market_cache.sqlite3"),
    os.getenv("FMP_API_KEY", ""),
    CONFIG["fmp"],
    hosted=bool(os.getenv("RENDER")),
)
roic_provider = ROICProvider(
    cache,
    cache_ttl_seconds=int(CONFIG["cache"]["prospect_seconds"]),
)
scanner = DailyScanner(
    cache,
    MarketDataSource(cache, CONFIG["screens"], CONFIG["criteria"]["average_volume_3m_min"]),
    CONFIG,
)
market_scan_lock = Lock()
SCAN_CHECK_SECONDS = 15 * 60


async def _daily_scan_loop() -> None:
    """Looks for a newly completed session and scans it once."""
    while True:
        try:
            await asyncio.to_thread(scanner.start_if_due)
        except Exception:
            LOGGER.exception("The daily scan check failed.")
        await asyncio.sleep(SCAN_CHECK_SECONDS)


async def _sp500_sync_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(
                sync_sp500_if_due,
                cache,
                int(CONFIG["market_movers"]["minimum_constituents"]),
            )
            retry_delay = 24 * 60 * 60
        except Exception:
            LOGGER.exception("Scheduled S&P 500 constituent sync failed.")
            retry_delay = 60 * 60
        await asyncio.sleep(retry_delay)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        await asyncio.to_thread(
            sync_sp500_if_due,
            cache,
            int(CONFIG["market_movers"]["minimum_constituents"]),
        )
    except Exception:
        LOGGER.exception("Startup S&P 500 constituent sync failed.")
    tasks = [asyncio.create_task(_sp500_sync_loop())]
    if CONFIG["screens"]["enabled"]:
        tasks.append(asyncio.create_task(_daily_scan_loop()))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        roic_provider.close()


app = FastAPI(
    title="Proofit Stock Screener API",
    version="0.1.0",
    lifespan=lifespan,
    dependencies=[Depends(auth.require_user)],
)
cors_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "https://barazaninaor.github.io",
]
cors_origins.extend(
    origin.strip().rstrip("/")
    for origin in os.getenv("FRONTEND_ORIGINS", "").split(",")
    if origin.strip()
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(dict.fromkeys(cors_origins)),
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=2000)


class ScreenerFilters(BaseModel):
    price_mode: str = "any"
    price_threshold: float = Field(default=10, gt=0)
    market_cap_bucket: str | None = None
    min_average_volume: float | None = Field(default=250_000, ge=0)
    min_short_percent: float | None = Field(default=None, ge=0)
    max_float_shares: float | None = Field(default=None, gt=0)
    min_year_range_ratio: float | None = Field(default=2, ge=0)
    trend: str | None = None


class ScreenerRequest(BaseModel):
    symbols: list[str] | None = None
    filters: ScreenerFilters = Field(default_factory=ScreenerFilters)

def _fill_company_facts(raw: dict[str, Any]) -> None:
    """Yahoo blocks company profiles on the hosted server. Finviz shows many of the same facts."""
    if raw.get("quote_type") is not None:
        return
    now = datetime.now(NEW_YORK)
    try:
        facts = company_facts(finviz_provider.get_snapshot(raw["symbol"]), now.date())
    except FinvizProviderError as error:
        LOGGER.warning("Company facts for %s are unavailable: %s", raw["symbol"], error)
        return
    filled = {name: value for name, value in facts.items() if raw.get(name) is None or raw[name] == raw["symbol"]}
    if not filled:
        return
    raw.update(filled)
    raw["finviz_fields"] = sorted(filled)
    raw["warnings"] = [item for item in raw.get("warnings", []) if not item.startswith("Company profile data")]
    raw["warnings"].append("Yahoo Finance did not return the company profile, so its facts come from Finviz.")
    if "short_percent_float" in filled:
        cache.save_short_snapshot(
            raw["symbol"], now.strftime("%G-W%V"), filled["short_percent_float"],
            raw.get("shares_short"), now.isoformat(timespec="seconds"),
        )


def _stock_report(symbol: str, include_analysis_data: bool = False, personal: bool = False) -> dict[str, Any]:
    """`personal` adds FMP data, which may only be shown to the owner of the key."""
    raw = provider.get_stock(symbol)
    _fill_company_facts(raw)
    if include_analysis_data:
        benchmark_settings = CONFIG["market_benchmarks"]
        sector_benchmark = (
            benchmark_settings.get("industries", {}).get(raw.get("industry"))
            or benchmark_settings.get("sectors", {}).get(raw.get("sector"))
        )
        benchmark_symbols = list(
            dict.fromkeys(
                item
                for item in (benchmark_settings["market"], sector_benchmark)
                if item
            )
        )
        try:
            raw["benchmark_histories"] = provider.get_benchmark_histories(
                benchmark_symbols,
                period=str(CONFIG["analysis"]["correlation_period"]),
            )
        except DataProviderError as error:
            LOGGER.warning("Could not retrieve benchmark histories for %s: %s", symbol, error)
            raw["benchmark_histories"] = {}
        fundamentals = provider.get_analysis_fundamentals(symbol)
        raw.update(fundamentals)
        raw.setdefault("warnings", []).extend(fundamentals["fundamental_warnings"])
    fmp: dict[str, Any] = {}
    if personal and fmp_provider.enabled:
        today = datetime.now(NEW_YORK).date()
        fmp = fmp_provider.stock_facts(raw["symbol"], today) | {"economy": fmp_provider.economy(today)}
        if raw.get("next_earnings") is None and fmp.get("next_report"):
            raw["next_earnings"] = fmp["next_report"]["date"]
            raw["fmp_fields"] = ["next_earnings"]
    report = analyze_stock(raw, CONFIG)
    report["weekly_history"] = complete_weekly_candles(raw["history"])
    if include_analysis_data:
        report["course_card"] = build_course_card(
            report, report["weekly_history"], CONFIG, _card_extras(report) | {"fmp": fmp}
        )
    for field in (
        "benchmark_histories",
        "quarterly_financials",
        "earnings_dates",
        "fundamental_warnings",
        "annual_financials",
        "institutional_holders",
        "splits",
    ):
        report.pop(field, None)
    return report


def _card_extras(report: dict[str, Any]) -> dict[str, Any]:
    """Data outside Yahoo's stock profile. Every part is optional."""
    symbol = report["symbol"]
    extras: dict[str, Any] = {}
    try:
        extras["finviz"] = finviz_provider.get_snapshot(symbol)
        peers = finviz_provider.get_peers(symbol)
        extras["peers"] = {"symbols": peers}
        histories = provider.get_benchmark_histories(
            peers, period=str(CONFIG["analysis"]["correlation_period"])
        )
        extras["peers"] |= peer_comparison(
            report["history"], histories, int(CONFIG["analysis"]["correlation_minimum_sessions"])
        )
    except (FinvizProviderError, DataProviderError) as error:
        LOGGER.warning("Some comparison data for %s is unavailable: %s", symbol, error)
    members = {stock["ticker"] for stock in cache.get_sp500_stocks()}
    extras["in_sp500"] = symbol in members if members else None
    extras["short_snapshots"] = cache.get_short_snapshots(symbol)
    extras["exchange_name"] = CONFIG["exchange_names"].get(report.get("exchange"))
    return extras


def _reports(symbols: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    unique_symbols = list(dict.fromkeys(symbol.strip().upper() for symbol in symbols if symbol.strip()))
    reports: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    with ThreadPoolExecutor(max_workers=min(5, max(1, len(unique_symbols)))) as executor:
        futures = {executor.submit(_stock_report, symbol): symbol for symbol in unique_symbols}
        for future in as_completed(futures):
            symbol = futures[future]
            try:
                reports.append(future.result())
            except DataProviderError as error:
                LOGGER.warning("Skipping %s from screener: %s", symbol, error)
                errors.append({"symbol": symbol, "message": str(error)})
    return reports, errors


def _compact_report(report: dict[str, Any]) -> dict[str, Any]:
    return {
        **report,
        "history": report["history"][-60:],
        "weekly_history": report["weekly_history"][-52:],
    }


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


@app.post("/auth/login")
def log_in(body: Credentials, request: Request) -> dict[str, str]:
    return {"token": auth.login(client_address(request), body.username, body.password)}


@app.post("/auth/logout")
def log_out(request: Request) -> dict[str, str]:
    auth.logout(bearer_token(request))
    return {"status": "ok"}


class SavedItems(BaseModel):
    items: dict[str, Any] = Field(max_length=500)


@app.get("/api/user-data")
def read_user_data(request: Request) -> dict[str, Any]:
    return {"username": request.state.username, "items": user_data.read(request.state.username)}


@app.post("/api/user-data")
def save_user_data(body: SavedItems, request: Request) -> dict[str, str]:
    user_data.save(request.state.username, body.items)
    return {"status": "ok"}


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/rules")
def rules() -> dict[str, Any]:
    return {
        "criteria": CONFIG["criteria"],
        "watchlist": CONFIG["watchlist"],
        "reference_watchlist": CONFIG["reference_watchlist"],
    }


@app.get("/api/ai/status")
def ai_status() -> dict[str, Any]:
    return gemini_configuration()


@app.get("/api/symbols")
def symbols(q: str = Query(min_length=1, max_length=12)) -> dict[str, Any]:
    return provider.search_symbols(q)


@app.get("/api/prospect/{symbol}")
def prospect(
    symbol: str,
    g_analyst: float | None = Query(default=None, ge=-1.0),
    g_analyst_date: date | None = None,
) -> dict[str, Any]:
    try:
        raw = roic_provider.get_prospect_data(symbol)
    except ROICTickerNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ROICProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    return build_prospect(raw, CONFIG["prospect"], g_analyst, g_analyst_date)


@app.get("/api/stocks/{symbol}")
def stock(symbol: str) -> dict[str, Any]:
    try:
        return _stock_report(symbol, include_analysis_data=True, personal=True)
    except DataProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@app.get("/api/stocks/{symbol}/peers")
def stock_peers(symbol: str) -> dict[str, Any]:
    try:
        peer_symbols = finviz_provider.get_peers(symbol)
    except FinvizProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    reports, errors = _reports(peer_symbols)
    reports_by_symbol = {report["symbol"]: report for report in reports}
    ordered_reports = [
        _compact_report(reports_by_symbol[peer_symbol])
        for peer_symbol in peer_symbols
        if peer_symbol in reports_by_symbol
    ]
    return {
        "symbol": symbol.strip().upper(),
        "source": "Finviz",
        "peer_symbols": peer_symbols,
        "stocks": ordered_reports,
        "errors": errors,
    }


@app.post("/api/stocks/{symbol}/ai-analysis")
def ai_analyze_stock(symbol: str) -> dict[str, Any]:
    try:
        if not gemini_configuration()["configured"]:
            raise GeminiNotConfigured(
                "Gemini is not configured. Add GEMINI_API_KEY to the project .env file."
            )
        report = _stock_report(symbol, include_analysis_data=True)
        analysis = generate_stock_analysis(report)
    except GeminiNotConfigured as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except DataProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except CourseMaterialError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error
    except GeminiAnalysisError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    return {
        "symbol": report["symbol"],
        **analysis,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/hot")
def hot(symbols: str | None = Query(default=None)) -> dict[str, Any]:
    if symbols:
        requested = [part for part in symbols.split(",") if part.strip()]
        results, errors = _reports(requested[:30])
        results.sort(
            key=lambda item: abs(item["change_percent"])
            if item["change_percent"] is not None
            else -1,
            reverse=True,
        )
        compact_results = [_compact_report(item) for item in results]
        return {
            "as_of": max(
                (item["history"][-1]["date"] for item in compact_results), default=None
            ),
            "stocks": compact_results,
            "errors": errors,
        }

    with market_scan_lock:
        return _market_scan_response()


def _market_scan_response() -> dict[str, Any]:
    mover_settings = CONFIG["market_movers"]
    universe_filter = str(mover_settings["universe_filter"])
    min_move = float(mover_settings["min_daily_move_percent"])
    min_relative_volume = float(mover_settings["min_relative_volume"])
    average_volume_period = int(CONFIG["indicators"]["average_volume_period"])
    scan_cache_key = (
        f"market-scan:v3:{universe_filter}:{min_move:g}:"
        f"{min_relative_volume:g}:{average_volume_period}"
    )
    cached_scan = cache.get(scan_cache_key)
    if (
        isinstance(cached_scan, dict)
        and isinstance(cached_scan.get("stocks"), list)
        and isinstance(cached_scan.get("market_scan"), dict)
    ):
        return cached_scan

    try:
        constituents = cache.get_sp500_stocks()
        if len(constituents) < int(mover_settings["minimum_constituents"]):
            raise HTTPException(
                status_code=503,
                detail="S&P 500 constituents are not available yet; retry shortly.",
            )
        universe_symbols = [stock["ticker"] for stock in constituents]
        history_by_symbol = provider.get_daily_histories(
            universe_symbols,
            period=str(mover_settings["history_period"]),
            batch_size=int(mover_settings["history_batch_size"]),
        )
    except HTTPException:
        raise
    except DataProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    screening_reports = {
        symbol: analyze_stock(
            {"symbol": symbol, "history": history, "warnings": [], "news": []},
            CONFIG,
        )
        for symbol, history in history_by_symbol.items()
        if len(history) >= 2
    }
    candidate_symbols = [
        symbol
        for symbol, report in screening_reports.items()
        if report["relative_volume"] is not None
        and report["change_percent"] is not None
        and report["relative_volume"] > min_relative_volume
        and abs(report["change_percent"]) >= min_move
    ]
    stocks_by_symbol = {stock["ticker"]: stock for stock in constituents}
    reports = []
    for symbol in candidate_symbols:
        constituent = stocks_by_symbol[symbol]
        history = history_by_symbol[symbol]
        report = analyze_stock(
            {
                "symbol": symbol,
                "name": constituent["company_name"],
                "sector": constituent["sector"],
                "history": history,
                "warnings": [],
                "news": [],
            },
            CONFIG,
        )
        report["weekly_history"] = complete_weekly_candles(history)
        reports.append(report)
    errors: list[dict[str, str]] = []
    gainers = sorted(
        (
            report for report in reports
            if report["change_percent"] is not None
            and report["change_percent"] >= min_move
            and report["relative_volume"] is not None
            and report["relative_volume"] > min_relative_volume
        ),
        key=lambda report: report["change_percent"],
        reverse=True,
    )
    losers = sorted(
        (
            report for report in reports
            if report["change_percent"] is not None
            and report["change_percent"] <= -min_move
            and report["relative_volume"] is not None
            and report["relative_volume"] > min_relative_volume
        ),
        key=lambda report: report["change_percent"],
    )
    results = [_compact_report(report) for report in gainers + losers]
    as_of = max(
        (history[-1]["date"] for history in history_by_symbol.values() if history),
        default=None,
    )
    scanned_count = len(screening_reports)
    response = {
        "as_of": as_of,
        "stocks": results,
        "errors": errors,
        "market_scan": {
            "universe": str(mover_settings["universe_label"]),
            "universe_size": len(universe_symbols),
            "scanned_count": scanned_count,
            "unavailable_count": len(universe_symbols) - len(history_by_symbol),
            "minimum_daily_move_percent": min_move,
            "minimum_relative_volume": min_relative_volume,
        },
    }
    cache.set(
        scan_cache_key,
        response,
        int(CONFIG["cache"]["market_scan_seconds"]),
    )
    return response


@app.post("/api/screener")
def screener(request: ScreenerRequest) -> dict[str, Any]:
    symbols_to_scan = request.symbols or CONFIG["watchlist"]
    if len(symbols_to_scan) > 30:
        raise HTTPException(status_code=422, detail="You can scan up to 30 symbols at a time.")
    if request.filters.price_mode not in {"any", "below", "above"}:
        raise HTTPException(status_code=422, detail="Invalid price filter.")
    allowed_caps = {"Mega Cap", "Large Cap", "Medium Cap", "Small Cap", "Tiny Cap"}
    if request.filters.market_cap_bucket and request.filters.market_cap_bucket not in allowed_caps:
        raise HTTPException(status_code=422, detail="Invalid market capitalization category.")
    if request.filters.trend and request.filters.trend not in {"Rising", "Falling", "Mixed"}:
        raise HTTPException(status_code=422, detail="Invalid trend selection.")

    reports, errors = _reports(symbols_to_scan)
    matches: list[dict[str, Any]] = []
    for report in reports:
        matches_filter, reasons = matches_screener(report, request.filters.model_dump())
        if matches_filter:
            report["match_reasons"] = reasons
            matches.append(report)
    return {
        "scanned": len(symbols_to_scan),
        "matches": [_compact_report(item) for item in matches],
        "errors": errors,
    }


@app.get("/api/ideas")
def ideas() -> dict[str, Any]:
    """Watchlists built from the last completed session. Opening the page also starts a due scan."""
    if CONFIG["screens"]["enabled"]:
        try:
            scanner.start_if_due()
        except Exception as error:
            LOGGER.warning("The scan check failed: %s", error)
    return ideas_response(cache, scanner)


@app.get("/api/ideas/status")
def ideas_status() -> dict[str, Any]:
    return scanner.state
