from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .cache import CacheStore, PostgresCache, SQLiteCache
from .gemini_analysis import (
    CourseMaterialError,
    GeminiAnalysisError,
    GeminiNotConfigured,
    generate_stock_analysis,
    gemini_configuration,
)
from .provider import DataProviderError, YFinanceProvider
from .rules import analyze_stock, complete_weekly_candles, matches_screener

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
provider = YFinanceProvider(
    cache,
    stock_ttl=int(CONFIG["cache"]["stock_seconds"]),
    symbols_ttl=int(CONFIG["cache"]["symbols_seconds"]),
    fallback_symbols_ttl=int(CONFIG["cache"]["fallback_symbols_seconds"]),
)

app = FastAPI(title="Proofit Stock Screener API", version="0.1.0")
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


class AIAnalysisRequest(BaseModel):
    notes: str = Field(default="", max_length=5_000)


def _stock_report(symbol: str) -> dict[str, Any]:
    raw = provider.get_stock(symbol)
    report = analyze_stock(raw, CONFIG)
    report["weekly_history"] = complete_weekly_candles(raw["history"])
    return report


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


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/rules")
def rules() -> dict[str, Any]:
    return {
        "criteria": CONFIG["criteria"],
        "watchlist": CONFIG["watchlist"],
        "course_watchlist": CONFIG["course_watchlist"],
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
        return _stock_report(symbol)
    except DataProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@app.post("/api/stocks/{symbol}/ai-analysis")
def ai_analyze_stock(symbol: str, request: AIAnalysisRequest) -> dict[str, str]:
    try:
        if not gemini_configuration()["configured"]:
            raise GeminiNotConfigured(
                "Gemini is not configured. Add GEMINI_API_KEY to the project .env file."
            )
        report = _stock_report(symbol)
        analysis = generate_stock_analysis(report, request.notes)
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
    requested = (
        [part for part in symbols.split(",") if part.strip()]
        if symbols
        else CONFIG["watchlist"]
    )
    results, errors = _reports(requested[:30])
    results.sort(
        key=lambda item: abs(item["change_percent"])
        if item["change_percent"] is not None
        else -1,
        reverse=True,
    )
    return {
        "as_of": max((item["history"][-1]["date"] for item in results), default=None),
        "stocks": results,
        "errors": errors,
    }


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
    return {"scanned": len(symbols_to_scan), "matches": matches, "errors": errors}