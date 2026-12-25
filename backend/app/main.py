from __future__ import annotations

import asyncio
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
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
from .knowledge import Knowledge
from .market_data import MarketDataSource
from .provider import NEW_YORK, DataProviderError, YFinanceProvider
from .rules import analyze_stock, complete_weekly_candles, peer_comparison
from .scanner import DailyScanner, ideas_response
from .screener import screener_response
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
knowledge = Knowledge(auth)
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
scanner = DailyScanner(
    cache,
    MarketDataSource(cache, CONFIG["screens"], CONFIG["criteria"]["average_volume_3m_min"]),
    CONFIG,
)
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
                int(CONFIG["sp500"]["minimum_constituents"]),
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
            int(CONFIG["sp500"]["minimum_constituents"]),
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
                LOGGER.warning("Skipping %s: %s", symbol, error)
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
        "criteria": CONFIG["criteria"] | {"no_entry_before_report_days": CONFIG["trade_rules"]["no_entry_before_report_days"]},
        "watchlist": CONFIG["watchlist"],
        "reference_watchlist": CONFIG["reference_watchlist"],
    }


@app.get("/api/ai/status")
def ai_status() -> dict[str, Any]:
    return gemini_configuration()


@app.get("/api/symbols")
def symbols(q: str = Query(min_length=1, max_length=12)) -> dict[str, Any]:
    return provider.search_symbols(q)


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


@app.get("/api/stocks")
def stocks(symbols: str = Query(min_length=1, max_length=400)) -> dict[str, Any]:
    """Short reports for the stocks of a personal list."""
    results, errors = _reports([part for part in symbols.split(",") if part.strip()][:30])
    return {"stocks": [_compact_report(item) for item in results], "errors": errors}


@app.get("/api/screener")
def screener() -> dict[str, Any]:
    """Every stock of the last daily scan, with the presets. The page applies the filters."""
    return screener_response(cache, CONFIG)


@app.get("/api/knowledge")
def course() -> dict[str, Any]:
    return {"groups": knowledge.groups()}


@app.get("/api/knowledge/pictures/{name}")
def course_picture(name: str) -> Response:
    picture = knowledge.picture(name)
    if picture is None:
        raise HTTPException(status_code=404, detail="There is no such picture.")
    return Response(picture, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})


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
