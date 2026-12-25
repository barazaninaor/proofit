from __future__ import annotations

import logging
import math
import re
import time
from datetime import date, datetime
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Protocol
from zoneinfo import ZoneInfo

import pandas as pd
import yaml
import yfinance as yf
from yfinance.exceptions import YFException, YFRateLimitError

from .cache import CacheStore

LOGGER = logging.getLogger(__name__)
# yfinance.download collects results in module-level variables, so two downloads
# at once (a page and the daily scan) would mix or lose each other's candles.
DOWNLOAD_LOCK = Lock()
NEW_YORK = ZoneInfo("America/New_York")
SYMBOL_LIST_PATH = Path(__file__).resolve().parents[1] / "config" / "symbols.yaml"
with SYMBOL_LIST_PATH.open(encoding="utf-8") as file:
    LOCAL_SYMBOLS = tuple(str(item).upper() for item in yaml.safe_load(file))

_SYMBOL_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9.-]{0,11}$")


class DataProviderError(RuntimeError):
    """Raised when a market-data provider cannot return required price history."""


class DataProvider(Protocol):
    def get_stock(self, symbol: str) -> dict[str, Any]: ...

    def get_benchmark_histories(
        self, symbols: list[str], period: str
    ) -> dict[str, list[dict[str, Any]]]: ...

    def get_analysis_fundamentals(self, symbol: str) -> dict[str, Any]: ...

    def search_symbols(self, query: str) -> dict[str, Any]: ...


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    cleaned = str(value).strip().replace(",", "").replace("$", "").replace("%", "")
    if not cleaned or cleaned in {"-", "--", "- -", "—", "–", "N/A", "nan", "NaN", "None"}:
        return None
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    if negative:
        cleaned = cleaned[1:-1]
    try:
        number = float(cleaned)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return -number if negative else number


def _fiscal_year(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year if 1900 <= year <= 2200 else None


def _normalize_label(value: str) -> str:
    label = re.sub(r"^\s*[+\-\u2212]\s*", "", value)
    label = label.replace("&", "and")
    return " ".join(label.lower().split())


def _closed_daily_history(history: pd.DataFrame) -> pd.DataFrame:
    if history.empty:
        return history
    now = datetime.now(NEW_YORK)
    last_session = history.index[-1]
    session_date = last_session.date()
    if session_date == now.date() and now.hour < 16:
        return history.iloc[:-1]
    if session_date == now.date() and now.hour == 16 and now.minute < 15:
        return history.iloc[:-1]
    return history


def _serialize_history(history: pd.DataFrame) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for timestamp, row in history.iterrows():
        record: dict[str, Any] = {"date": timestamp.date().isoformat()}
        for field in ("Open", "High", "Low", "Close", "Volume"):
            record[field.lower()] = _number(row.get(field))
        record["adj_close"] = _number(row.get("Adj Close"))
        rows.append(record)
    return rows


def _info_date(value: Any) -> str | None:
    seconds = _number(value)
    if seconds is None:
        return None
    moment = pd.Timestamp("1970-01-01", tz="UTC") + pd.Timedelta(seconds=seconds)
    return moment.tz_convert(NEW_YORK).date().isoformat()


def _profile_fields(info: dict[str, Any]) -> dict[str, Any]:
    """Company facts for the course card. Yahoo growth and holdings are fractions."""

    def percent(name: str) -> float | None:
        value = _number(info.get(name))
        return None if value is None else round(value * 100, 2)

    shares, before = _number(info.get("sharesShort")), _number(info.get("sharesShortPriorMonth"))
    listed = _number(info.get("firstTradeDateMilliseconds"))
    dividend = _number(info.get("dividendYield"))
    return {
        "summary": info.get("longBusinessSummary"),
        "website": info.get("website"),
        "employees": _number(info.get("fullTimeEmployees")),
        "days_to_cover": _number(info.get("shortRatio")),
        "shares_short_prior": before,
        "short_change_percent": round((shares / before - 1) * 100, 2) if shares is not None and before else None,
        "short_date": _info_date(info.get("dateShortInterest")),
        "trailing_eps": _number(info.get("trailingEps")),
        "forward_eps": _number(info.get("forwardEps")),
        "profit_margin_percent": percent("profitMargins"),
        "info_revenue_growth_percent": percent("revenueGrowth"),
        # Yahoo leaves the field out for companies that pay nothing.
        "dividend_yield": dividend if dividend is not None else 0.0 if info.get("marketCap") else None,
        "institutions_percent": percent("heldPercentInstitutions"),
        "insiders_percent": percent("heldPercentInsiders"),
        "first_trade_date": None if listed is None else _info_date(listed / 1000),
        "next_earnings": _info_date(info.get("earningsTimestampStart") or info.get("earningsTimestamp")),
        "target_high_price": _number(info.get("targetHighPrice")),
        "target_low_price": _number(info.get("targetLowPrice")),
        "analyst_count": _number(info.get("numberOfAnalystOpinions")),
        "analyst_rating": info.get("recommendationKey"),
    }


RATE_LIMIT_WAIT_SECONDS = 12


def _patiently(read: Callable[[], Any]) -> Any:
    """Yahoo's request limit passes within seconds, so one wait saves the page."""
    try:
        return read()
    except YFRateLimitError:
        time.sleep(RATE_LIMIT_WAIT_SECONDS)
        return read()


class YFinanceProvider:
    def __init__(
        self,
        cache: CacheStore,
        stock_ttl: int,
        symbols_ttl: int,
        fallback_symbols_ttl: int,
        benchmark_history_ttl: int = 86_400,
        financials_ttl: int = 21_600,
        financials_fallback_ttl: int = 900,
    ) -> None:
        self.cache = cache
        self.stock_ttl = stock_ttl
        self.symbols_ttl = symbols_ttl
        self.fallback_symbols_ttl = fallback_symbols_ttl
        self.benchmark_history_ttl = benchmark_history_ttl
        self.financials_ttl = financials_ttl
        self.financials_fallback_ttl = financials_fallback_ttl

    def close(self) -> None:
        return None

    def get_stock(self, symbol: str) -> dict[str, Any]:
        symbol = symbol.strip().upper()
        cached = self.cache.get(f"stock:v7:{symbol}")
        if cached is not None:
            return cached

        ticker = yf.Ticker(symbol)
        warnings: list[str] = []
        try:
            # Yahoo can answer a blocked server with an empty profile instead of an error.
            info = _patiently(ticker.get_info) or {}
        except Exception as error:
            LOGGER.warning("Yahoo Finance profile lookup failed for %s: %s", symbol, error)
            info = {}
        if not info:
            warnings.append("Company profile data could not be retrieved from Yahoo Finance.")

        try:
            history = _patiently(
                lambda: ticker.history(period="max", interval="1d", auto_adjust=False, actions=False)
            )
        except Exception as error:
            LOGGER.error("Yahoo Finance price history failed for %s: %s", symbol, error)
            raise DataProviderError(f"Could not load price data for {symbol}.") from error

        history = _closed_daily_history(history)
        if history.empty or "Close" not in history or not history["Close"].notna().any():
            raise DataProviderError(f"No closing-price history is available for {symbol}.")

        rows = _serialize_history(history)
        if len(rows) < 2:
            raise DataProviderError(f"Not enough completed candles are available for {symbol}.")

        short_pct = _number(info.get("shortPercentOfFloat"))
        float_shares = _number(info.get("floatShares"))
        shares_short = _number(info.get("sharesShort"))
        if short_pct is not None:
            # Yahoo always returns a fraction; heavily shorted stocks can pass 1 (100%).
            short_pct = short_pct * 100
        elif shares_short is not None and float_shares:
            short_pct = shares_short / float_shares * 100

        now = datetime.now(NEW_YORK)
        week = now.strftime("%G-W%V")
        if short_pct is not None:
            self.cache.save_short_snapshot(
                symbol,
                week,
                short_pct,
                shares_short,
                now.isoformat(timespec="seconds"),
            )

        result = {
            "symbol": symbol,
            "name": info.get("shortName") or info.get("longName") or symbol,
            "exchange": info.get("exchange"),
            "quote_type": info.get("quoteType"),
            "fund_category": info.get("category"),
            "sector": info.get("sector"),
            "industry": info.get("industry"),
            "market_cap": _number(info.get("marketCap")),
            "shares_outstanding": _number(info.get("sharesOutstanding")),
            "float_shares": float_shares,
            "shares_short": shares_short,
            "short_percent_float": short_pct,
            "trailing_pe": _number(info.get("trailingPE")),
            "forward_pe": _number(info.get("forwardPE")),
            "beta": _number(info.get("beta")),
            "target_mean_price": _number(info.get("targetMeanPrice")),
            "52_week_high": _number(info.get("fiftyTwoWeekHigh")),
            "52_week_low": _number(info.get("fiftyTwoWeekLow")),
            **_profile_fields(info),
            "history": rows,
            "warnings": warnings,
        }
        try:
            result["news"] = self._get_news(ticker)
        except Exception as error:
            LOGGER.warning("Yahoo Finance news lookup failed for %s: %s", symbol, error)
            result["news"] = []
        if not result["news"]:
            try:
                result["news"] = self._search_news(symbol)
            except Exception as error:
                LOGGER.warning("Yahoo Finance news search failed for %s: %s", symbol, error)
                result["warnings"].append("News is unavailable from the current data provider.")

        self.cache.set(f"stock:v7:{symbol}", result, self.stock_ttl)
        return result

    def get_benchmark_histories(
        self, symbols: list[str], period: str
    ) -> dict[str, list[dict[str, Any]]]:
        normalized_symbols = list(
            dict.fromkeys(symbol.strip().upper() for symbol in symbols if symbol.strip())
        )
        histories: dict[str, list[dict[str, Any]]] = {}
        missing_symbols: list[str] = []
        for symbol in normalized_symbols:
            cached = self.cache.get(f"benchmark:v1:{period}:{symbol}")
            if isinstance(cached, list) and cached:
                histories[symbol] = cached
            else:
                missing_symbols.append(symbol)

        if missing_symbols:
            downloaded = self.get_daily_histories(
                missing_symbols,
                period=period,
                batch_size=len(missing_symbols),
            )
            histories.update(downloaded)
            for symbol, history in downloaded.items():
                self.cache.set(
                    f"benchmark:v1:{period}:{symbol}",
                    history,
                    self.benchmark_history_ttl,
                )
        return histories

    def get_analysis_fundamentals(self, symbol: str) -> dict[str, Any]:
        symbol = symbol.strip().upper()
        cache_key = f"analysis-fundamentals:v2:{symbol}"
        cached = self.cache.get(cache_key)
        if isinstance(cached, dict):
            return cached

        ticker = yf.Ticker(symbol)
        warnings: list[str] = []
        quarterly_financials: list[dict[str, Any]] = []
        earnings_dates: list[dict[str, Any]] = []
        try:
            statement = ticker.quarterly_income_stmt
            if statement is not None and not statement.empty:
                quarterly_financials = self._serialize_quarterly_financials(statement)
            else:
                warnings.append("Quarterly revenue and earnings are unavailable.")
        except (ImportError, OSError, ValueError, YFException) as error:
            LOGGER.warning("Yahoo Finance quarterly income statement failed for %s: %s", symbol, error)
            warnings.append("Quarterly revenue and earnings are unavailable.")

        try:
            dates = ticker.get_earnings_dates(limit=20)
            if dates is not None and not dates.empty:
                earnings_dates = self._serialize_earnings_dates(dates)
            else:
                warnings.append("Historical earnings announcement dates are unavailable.")
        except (ImportError, OSError, ValueError, YFException) as error:
            LOGGER.warning("Yahoo Finance earnings dates failed for %s: %s", symbol, error)
            warnings.append("Historical earnings announcement dates are unavailable.")

        result = {
            "quarterly_financials": quarterly_financials,
            "earnings_dates": earnings_dates,
            **self._course_extras(ticker, symbol),
            "fundamental_warnings": list(dict.fromkeys(warnings)),
        }
        ttl = (
            self.financials_ttl
            if quarterly_financials or earnings_dates
            else self.financials_fallback_ttl
        )
        self.cache.set(cache_key, result, ttl)
        return result

    def _course_extras(self, ticker: yf.Ticker, symbol: str) -> dict[str, Any]:
        """Optional rows of the course card. A failed part stays empty and is logged."""
        cutoff = pd.Timestamp.now() - pd.DateOffset(months=6)

        def annual() -> list[dict[str, Any]]:
            frame = ticker.income_stmt
            return [] if frame is None or frame.empty else self._serialize_quarterly_financials(frame)

        def upgrades() -> list[dict[str, Any]]:
            frame = ticker.upgrades_downgrades
            if frame is None or frame.empty:
                return []
            return [
                {
                    "date": pd.Timestamp(when).date().isoformat(), "firm": row.get("Firm"),
                    "grade": row.get("ToGrade") or None, "action": row.get("Action") or None,
                    "target": _number(row.get("currentPriceTarget")) or None,
                }
                for when, row in frame.sort_index(ascending=False).head(6).iterrows()
            ]

        def insiders() -> list[dict[str, Any]]:
            frame = ticker.insider_transactions
            if frame is None or frame.empty:
                return []
            rows = []
            for _index, row in frame.iterrows():
                when, text = pd.Timestamp(row.get("Start Date")), str(row.get("Text") or "")
                if pd.isna(when) or when < cutoff or not text.lower().startswith(("sale", "purchase")):
                    continue
                rows.append({
                    "date": when.date().isoformat(), "name": row.get("Insider"), "position": row.get("Position"),
                    "side": "buy" if text.lower().startswith("purchase") else "sell", "value": _number(row.get("Value")),
                })
            return rows[:40]

        def holders() -> list[dict[str, Any]]:
            frame = ticker.institutional_holders
            if frame is None or frame.empty:
                return []
            return [
                {
                    "name": str(row.get("Holder")), "date": pd.Timestamp(row.get("Date Reported")).date().isoformat(),
                    "percent": None if (held := _number(row.get("pctHeld"))) is None else round(held * 100, 2),
                    "change_percent": None if (change := _number(row.get("pctChange"))) is None else round(change * 100, 2),
                }
                for _index, row in frame.iterrows()
            ]

        def splits() -> list[dict[str, Any]]:
            series = ticker.splits
            return [] if series is None else [
                {"date": when.date().isoformat(), "ratio": float(ratio)} for when, ratio in series.items() if ratio
            ]

        extras: dict[str, Any] = {}
        for name, read in {
            "annual_financials": annual, "analyst_changes": upgrades, "insider_trades": insiders,
            "institutional_holders": holders, "splits": splits,
        }.items():
            try:
                extras[name] = read()
            except Exception as error:
                LOGGER.warning("Yahoo Finance %s failed for %s: %s", name, symbol, error)
                extras[name] = []
        return extras

    @staticmethod
    def _df_to_year_map(df: Any) -> dict[int, dict[str, float | None]]:
        if df is None or getattr(df, "empty", True):
            return {}
        by_year: dict[int, dict[str, float | None]] = {}
        for col in df.columns:
            ts = pd.Timestamp(col)
            year = _fiscal_year(ts.year)
            if year is None or year > date.today().year:
                continue
            row_map: dict[str, float | None] = {}
            for idx, val in df[col].items():
                label = _normalize_label(str(idx))
                row_map[label] = _number(val)
            by_year[year] = row_map
        return dict(sorted(by_year.items()))

    @staticmethod
    def _pick(year_rows: dict[str, float | None], *aliases: str) -> float | None:
        for alias in aliases:
            val = year_rows.get(_normalize_label(alias))
            if val is not None:
                return val
        return None

    def get_prospect_data(self, symbol: str) -> dict[str, Any]:
        normalized = symbol.strip().upper()
        if not _SYMBOL_PATTERN.fullmatch(normalized):
            raise DataProviderError("Enter a valid stock symbol.")

        cache_key = f"prospect:yfinance:v3:{normalized}"
        cached = self.cache.get(cache_key)
        if isinstance(cached, dict):
            return cached

        ticker_obj = yf.Ticker(normalized)
        warnings: list[str] = []
        try:
            info: dict[str, Any] = ticker_obj.get_info() or {}
        except Exception as error:
            LOGGER.warning("Yahoo Finance metadata failed for %s: %s", normalized, error)
            info = {}
            warnings.append("Company metadata could not be retrieved from Yahoo Finance.")

        try:
            inc_map = self._df_to_year_map(getattr(ticker_obj, "income_stmt", None))
            bal_map = self._df_to_year_map(getattr(ticker_obj, "balance_sheet", None))
            cf_map = self._df_to_year_map(getattr(ticker_obj, "cash_flow", None))
        except Exception as error:
            LOGGER.error("Yahoo Finance annual statements failed for %s: %s", normalized, error)
            raise DataProviderError(
                f"Could not load annual financial statements for {normalized}."
            ) from error

        if not inc_map and not bal_map and not cf_map:
            raise DataProviderError(
                f"Yahoo Finance returned no annual financial statements for {normalized}."
            )
        if not inc_map or not bal_map or not cf_map:
            warnings.append(
                f"Yahoo Finance returned partial annual financial statements for {normalized}."
            )

        currency = info.get("financialCurrency") or info.get("currency")
        price_currency = info.get("currency") or currency
        price = _number(info.get("currentPrice") or info.get("regularMarketPrice"))
        if price is None:
            try:
                hist = ticker_obj.history(
                    period="5d", interval="1d", auto_adjust=False, actions=False
                )
                closed = _closed_daily_history(hist)
                if not closed.empty and "Close" in closed and closed["Close"].notna().any():
                    price = _number(closed["Close"].dropna().iloc[-1])
            except Exception:
                price = None

        name = info.get("longName") or info.get("shortName") or normalized
        exchange = info.get("exchange")
        eps_ttm = _number(info.get("trailingEps"))

        years = sorted(set(inc_map) | set(bal_map) | set(cf_map))
        income_recs: list[dict[str, Any]] = []
        balance_recs: list[dict[str, Any]] = []
        cash_flow_recs: list[dict[str, Any]] = []
        per_share_recs: list[dict[str, Any]] = []
        profitability_recs: list[dict[str, Any]] = []
        multiples_recs: list[dict[str, Any]] = []

        for year in years:
            inc = inc_map.get(year, {})
            bal = bal_map.get(year, {})
            cf = cf_map.get(year, {})

            rev = self._pick(inc, "total revenue", "operating revenue", "revenue")
            cogs = self._pick(inc, "cost of revenue", "reconciled cost of revenue")
            gp = self._pick(inc, "gross profit")
            opex = self._pick(inc, "operating expense")
            sga = self._pick(inc, "selling general and administration")
            rnd = self._pick(inc, "research and development")
            op_inc = self._pick(
                inc, "operating income", "total operating income as reported"
            )
            net_int = self._pick(inc, "net interest income", "interest expense")
            pretax = self._pick(inc, "pretax income")
            tax = self._pick(inc, "tax provision")
            net_inc = self._pick(
                inc,
                "net income common stockholders",
                "net income",
                "net income continuous operations",
            )
            diluted_eps = self._pick(inc, "diluted eps")
            basic_eps = self._pick(inc, "basic eps")
            diluted_shares_inc = self._pick(inc, "diluted average shares")
            basic_shares_inc = self._pick(inc, "basic average shares")

            if (
                diluted_eps is None
                and net_inc is not None
                and diluted_shares_inc
                and diluted_shares_inc > 0
            ):
                diluted_eps = net_inc / diluted_shares_inc
            if (
                basic_eps is None
                and net_inc is not None
                and basic_shares_inc
                and basic_shares_inc > 0
            ):
                basic_eps = net_inc / basic_shares_inc

            cash_sti = self._pick(
                bal,
                "cash cash equivalents and short term investments",
                "cash and cash equivalents",
            )
            ar = self._pick(bal, "accounts receivable", "receivables")
            inv = self._pick(bal, "inventory")
            cur_assets = self._pick(bal, "current assets")
            tot_assets = self._pick(bal, "total assets")
            ap = self._pick(bal, "accounts payable", "payables")
            cur_liab = self._pick(bal, "current liabilities")
            lt_debt = self._pick(
                bal,
                "long term debt",
                "long term debt and capital lease obligation",
            )
            tot_liab = self._pick(
                bal, "total liabilities net minority interest", "total liabilities"
            )
            retained = self._pick(bal, "retained earnings")
            apic = self._pick(bal, "additional paid in capital")
            common_stk = self._pick(bal, "common stock")
            treasury = self._pick(bal, "treasury stock")
            tot_eq = self._pick(
                bal,
                "stockholders equity",
                "total equity gross minority interest",
                "common stock equity",
            )
            tot_l_and_e = self._pick(bal, "total liabilities and stockholders equity")
            shares = self._pick(bal, "share issued", "ordinary shares number")

            da = self._pick(
                cf, "depreciation and amortization", "depreciation amortization depletion"
            )
            sbc = self._pick(cf, "stock based compensation")
            ocf = self._pick(
                cf, "operating cash flow", "cash flow from continuing operating activities"
            )
            capex = self._pick(cf, "capital expenditure")
            fcf = self._pick(cf, "free cash flow")
            if fcf is None and ocf is not None and capex is not None:
                fcf = ocf + capex if capex < 0 else ocf - capex
            div_paid = self._pick(cf, "cash dividends paid", "common stock dividend paid")

            bvps = (
                (tot_eq / shares)
                if (tot_eq is not None and shares and shares > 0)
                else None
            )

            income_recs.append(
                {
                    "period_type": "annual",
                    "fiscal_year": year,
                    "currency": currency,
                    "is_sales_revenue_turnover": rev,
                    "is_cogs": cogs,
                    "is_gross_profit": gp,
                    "is_operating_expn": opex,
                    "is_sg_and_a_expense": sga,
                    "is_operating_expenses_r_and_d": rnd,
                    "is_oper_income": op_inc,
                    "is_net_interest_expense": net_int,
                    "is_pretax_income": pretax,
                    "is_inc_tax_exp": tax,
                    "is_net_income": net_inc,
                    "diluted_eps": diluted_eps,
                    "eps": basic_eps,
                    "is_avg_num_sh_for_eps": basic_shares_inc,
                    "is_sh_for_diluted_eps": diluted_shares_inc,
                }
            )
            balance_recs.append(
                {
                    "period_type": "annual",
                    "fiscal_year": year,
                    "currency": currency,
                    "bs_c_and_ce_and_sti_detailed": cash_sti,
                    "bs_accts_rec_excl_notes_rec": ar,
                    "bs_inventories": inv,
                    "bs_cur_asset_report": cur_assets,
                    "bs_tot_asset": tot_assets,
                    "bs_acct_payable": ap,
                    "bs_cur_liab": cur_liab,
                    "bs_lt_borrow": lt_debt,
                    "bs_tot_liab": tot_liab,
                    "bs_pure_retained_earnings": retained,
                    "bs_add_paid_in_cap": apic,
                    "bs_common_stock": common_stk,
                    "bs_amt_of_tsy_stock": treasury,
                    "bs_total_equity": tot_eq,
                    "bs_tot_liab_and_eqy": tot_l_and_e,
                    "bs_sh_out": shares,
                }
            )
            cash_flow_recs.append(
                {
                    "period_type": "annual",
                    "fiscal_year": year,
                    "currency": currency,
                    "cf_depr_amort": da,
                    "cf_stock_based_compensation": sbc,
                    "cf_cash_from_oper": ocf,
                    "cf_cap_expenditures": capex,
                    "cf_free_cash_flow": fcf,
                    "cf_dvd_paid": div_paid,
                }
            )
            per_share_recs.append(
                {
                    "period_type": "annual",
                    "fiscal_year": year,
                    "currency": currency,
                    "book_val_per_sh": bvps,
                }
            )
            profitability_recs.append(
                {
                    "period_type": "annual",
                    "fiscal_year": year,
                    "currency": currency,
                    "return_on_inv_capital": None,
                }
            )
            multiples_recs.append(
                {
                    "period_type": "annual",
                    "fiscal_year": year,
                    "currency": currency,
                    "average_price_earnings_ratio": None,
                }
            )

        if len(years) < 11:
            warnings.append(
                f"Yahoo Finance returned {len(years)} annual periods; "
                "11 periods are needed for a 10-year growth rate."
            )

        result = {
            "source": "Yahoo Finance",
            "ticker": {
                "symbol": normalized,
                "name": name,
                "exchange": exchange,
                "identifier": f"{exchange}:{normalized}" if exchange else normalized,
            },
            "annual": {
                "income": income_recs,
                "balance": balance_recs,
                "cash_flow": cash_flow_recs,
                "per_share": per_share_recs,
                "profitability": profitability_recs,
                "multiples": multiples_recs,
            },
            "ttm": {"period_type": "ttm", "diluted_eps": eps_ttm},
            "price": {"close": price, "currency": price_currency},
            "warnings": warnings,
        }
        self.cache.set(cache_key, result, self.financials_ttl)
        return result

    @staticmethod
    def _serialize_quarterly_financials(statement: pd.DataFrame) -> list[dict[str, Any]]:
        revenue_row = next(
            (
                row_name
                for row_name in ("Total Revenue", "Operating Revenue", "Revenue")
                if row_name in statement.index
            ),
            None,
        )
        earnings_row = next(
            (
                row_name
                for row_name in (
                    "Net Income Common Stockholders",
                    "Net Income",
                    "Net Income From Continuing Operations",
                )
                if row_name in statement.index
            ),
            None,
        )
        periods: list[dict[str, Any]] = []
        for timestamp in statement.columns:
            period = pd.Timestamp(timestamp)
            periods.append(
                {
                    "period": period.date().isoformat(),
                    "revenue": _number(statement.at[revenue_row, timestamp])
                    if revenue_row is not None
                    else None,
                    "net_income": _number(statement.at[earnings_row, timestamp])
                    if earnings_row is not None
                    else None,
                    **(
                        {"eps": _number(statement.at["Diluted EPS", timestamp])}
                        if "Diluted EPS" in statement.index
                        else {}
                    ),
                }
            )
        return sorted(periods, key=lambda item: item["period"], reverse=True)

    @staticmethod
    def _serialize_earnings_dates(dates: pd.DataFrame) -> list[dict[str, Any]]:
        announcements: list[dict[str, Any]] = []
        for timestamp, row in dates.iterrows():
            date = pd.Timestamp(timestamp)
            date = date.tz_localize(NEW_YORK) if date.tzinfo is None else date.tz_convert(NEW_YORK)
            announcements.append(
                {
                    "date": date.isoformat(timespec="seconds"),
                    "reported_eps": _number(row.get("Reported EPS")),
                }
            )
        return announcements

    def get_daily_histories(
        self,
        symbols: list[str],
        period: str,
        batch_size: int = 100,
    ) -> dict[str, list[dict[str, Any]]]:
        normalized_symbols = list(
            dict.fromkeys(symbol.strip().upper() for symbol in symbols if symbol.strip())
        )
        if not normalized_symbols:
            return {}
        if batch_size <= 0:
            raise ValueError("The history batch size must be positive.")

        histories: dict[str, list[dict[str, Any]]] = {}
        failed_batches = 0
        for offset in range(0, len(normalized_symbols), batch_size):
            batch = normalized_symbols[offset:offset + batch_size]
            try:
                with DOWNLOAD_LOCK:
                    downloaded = yf.download(
                        batch,
                        period=period,
                        interval="1d",
                        auto_adjust=False,
                        actions=False,
                        group_by="ticker",
                        threads=8,
                        progress=False,
                        timeout=20,
                    )
            except Exception as error:
                failed_batches += 1
                LOGGER.warning(
                    "Yahoo Finance history batch failed at offset %s: %s",
                    offset,
                    error,
                )
                continue

            if downloaded is None or downloaded.empty:
                failed_batches += 1
                LOGGER.warning(
                    "Yahoo Finance returned no history for batch at offset %s.",
                    offset,
                )
                continue

            for symbol in batch:
                history = self._extract_ticker_history(downloaded, symbol, len(batch))
                if history.empty or "Close" not in history:
                    continue
                closed_history = _closed_daily_history(history)
                if closed_history.empty or not closed_history["Close"].notna().any():
                    continue
                histories[symbol] = _serialize_history(closed_history)

        if not histories:
            raise DataProviderError("No daily price history is available for the index scan.")
        if failed_batches:
            LOGGER.warning(
                "Yahoo Finance index scan had %s failed history batches.",
                failed_batches,
            )
        missing_symbols = len(normalized_symbols) - len(histories)
        if missing_symbols:
            LOGGER.warning(
                "Yahoo Finance history was unavailable for %s of %s index symbols.",
                missing_symbols,
                len(normalized_symbols),
            )
        return histories

    @staticmethod
    def _extract_ticker_history(
        downloaded: pd.DataFrame,
        symbol: str,
        batch_size: int,
    ) -> pd.DataFrame:
        if not isinstance(downloaded.columns, pd.MultiIndex):
            return downloaded if batch_size == 1 else pd.DataFrame()
        for level in range(downloaded.columns.nlevels):
            if symbol in downloaded.columns.get_level_values(level):
                return downloaded.xs(symbol, axis=1, level=level, drop_level=True)
        return pd.DataFrame()

    def search_symbols(self, query: str) -> dict[str, Any]:
        query = query.strip().upper()
        if not query:
            return {"matches": [], "source": "local", "warning": None}
        cached = self.cache.get(f"symbols:v2:{query}")
        if cached is not None:
            return cached

        local_matches = [
            {"symbol": symbol, "name": symbol, "exchange": "US"}
            for symbol in LOCAL_SYMBOLS
            if symbol.startswith(query)
        ]
        try:
            results = yf.Search(query, max_results=30, news_count=0).quotes
        except Exception as error:
            LOGGER.warning("Yahoo Finance symbol search failed for %s: %s", query, error)
            response = {
                "matches": local_matches[:12],
                "source": "local",
                "warning": "Yahoo search is currently unavailable; showing matches from the local symbol list.",
            }
            self.cache.set(f"symbols:v2:{query}", response, self.fallback_symbols_ttl)
            return response

        remote_matches = [
            {
                "symbol": str(item["symbol"]).upper(),
                "name": str(item.get("shortname") or item.get("longname") or item["symbol"]),
                "exchange": str(item.get("exchange") or ""),
            }
            for item in results
            if item.get("symbol")
            and str(item["symbol"]).upper().startswith(query)
            and item.get("quoteType") == "EQUITY"
        ]
        seen = {item["symbol"] for item in remote_matches}
        matches = (remote_matches + [item for item in local_matches if item["symbol"] not in seen])[:12]
        source = "yahoo" if remote_matches else "local"
        response = {
            "matches": matches,
            "source": source,
            "warning": None if source == "yahoo" else "No Yahoo results found; showing matches from the local symbol list.",
        }
        ttl = self.symbols_ttl if source == "yahoo" else self.fallback_symbols_ttl
        self.cache.set(f"symbols:v2:{query}", response, ttl)
        return response

    @staticmethod
    def _search_news(symbol: str) -> list[dict[str, str]]:
        """Second source for headlines; keeps only those that Yahoo links to the stock."""
        return [
            {"title": str(item["title"]), "publisher": str(item.get("publisher") or ""), "url": str(item.get("link") or "")}
            for item in yf.Search(symbol, max_results=1, news_count=10).news
            if item.get("title") and symbol in (item.get("relatedTickers") or [])
        ][:8]

    @staticmethod
    def _get_news(ticker: yf.Ticker) -> list[dict[str, str]]:
        news: list[dict[str, str]] = []
        for item in ticker.news[:8]:
            content = item.get("content", item)
            title = content.get("title")
            if not title:
                continue
            canonical_url = content.get("canonicalUrl") or {}
            publisher = content.get("provider", {})
            news.append(
                {
                    "title": str(title),
                    "publisher": str(publisher.get("displayName") or ""),
                    "url": str(canonical_url.get("url") or content.get("link") or ""),
                }
            )
        return news