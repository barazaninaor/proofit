from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Any
from urllib.parse import quote

import httpx
import yfinance as yf
from lxml import html

from .cache import CacheStore

ROIC_BASE = "https://www.roic.ai/quote/"
_SYMBOL_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9.-]{0,11}$")
_YEAR_PATTERN = re.compile(r"^(19\d{2}|20\d{2})\s*Y$")

_INCOME_FIELDS: dict[str, tuple[str, ...]] = {
    "is_sales_revenue_turnover": (
        "sales/revenue/turnover",
        "sales and services revenue",
        "revenue",
    ),
    "is_cogs": ("cost of revenue", "cost of goods and services"),
    "is_gross_profit": ("gross profit",),
    "is_operating_expn": ("operating expenses",),
    "is_sg_and_a_expense": (
        "selling, general and admin",
        "selling, general and administrative",
    ),
    "is_operating_expenses_r_and_d": ("research and development",),
    "is_other_operating_expenses": (
        "other operating expense",
        "other operating income",
    ),
    "is_oper_income": ("operating income (loss)", "operating income"),
    "is_net_interest_expense": ("interest expense, net", "net interest expense"),
    "is_other_nonop_income_loss": (
        "other non-op (income) loss",
        "other non-operating income loss",
    ),
    "is_pretax_income": ("pretax income", "pre-tax income"),
    "is_inc_tax_exp": ("income tax expense (benefit)", "income tax"),
    "is_min_noncontrol_interest_credits": ("minority interest",),
    "is_net_income": ("net income, gaap", "net income"),
    "eps": ("basic eps, gaap", "basic eps"),
    "diluted_eps": ("diluted eps, gaap", "diluted eps"),
    "is_avg_num_sh_for_eps": ("basic weighted avg shares",),
    "is_sh_for_diluted_eps": ("diluted weighted avg shares",),
}

_BALANCE_FIELDS: dict[str, tuple[str, ...]] = {
    "bs_c_and_ce_and_sti_detailed": ("cash, cash equivalents and sti",),
    "bs_accts_rec_excl_notes_rec": ("accounts receivable, net",),
    "bs_acct_note_rcv": ("accounts and notes receiv",),
    "bs_inventories": ("inventories",),
    "bs_other_current_assets_detailed": ("other st assets",),
    "bs_cur_asset_report": ("total current assets",),
    "bs_lt_invest": ("lt investments",),
    "bs_net_fix_asset": ("property, plant and equipment, net",),
    "bs_goodwill": ("goodwill",),
    "bs_other_intangible_assets_detailed": ("other intangible assets",),
    "bs_other_noncurrent_assets_detailed": ("other lt assets",),
    "bs_tot_asset": ("total assets",),
    "bs_acct_payable": ("accounts payable",),
    "bs_accrual": ("accrued liabilities",),
    "bs_short_term_debt_detailed": ("st debt",),
    "bs_st_borrow": ("st borrowings",),
    "bs_st_capital_lease_obligations": ("st finance leases",),
    "bs_st_deferred_revenue": ("deferred revenue",),
    "bs_other_current_liabs_detailed": ("other st liabilities",),
    "bs_cur_liab": ("total current liabilities",),
    "bs_lt_borrow": ("lt debt", "lt borrowings"),
    "bs_lt_capital_lease_obligations": ("lt finance leases",),
    "bs_other_noncurrent_liabs_detailed": ("other lt liabilities",),
    "bs_tot_liab": ("total liabilities",),
    "bs_pure_retained_earnings": ("retained earnings",),
    "bs_add_paid_in_cap": (
        "additional paid in capital",
        "share capital and apic",
    ),
    "bs_common_stock": ("common stock",),
    "bs_minority_noncontrolling_interest": ("minority/non controlling interest",),
    "bs_amt_of_tsy_stock": ("treasury stock",),
    "bs_eqty_bef_minority_int_detailed": ("equity before minority interest",),
    "bs_total_equity": ("total equity", "shareholders' equity"),
    "bs_tot_liab_and_eqy": ("total liabilities and equity",),
    "bs_sh_out": ("shares outstanding",),
    "bs_pfd_eqty_and_hybrid_cptl": ("preferred equity and hybrid capital",),
}

_CASH_FLOW_FIELDS: dict[str, tuple[str, ...]] = {
    "cf_net_inc": ("net income",),
    "cf_depr_amort": ("depreciation and amortization",),
    "cf_chng_non_cash_work_cap": ("chg in non-cash work cap",),
    "cf_def_inc_tax": ("deferred income taxes",),
    "cf_stock_based_compensation": ("stock-based compensation",),
    "cf_other_non_cash_adj_less_detailed": ("other non-cash adj",),
    "cf_cash_from_oper": ("cash from operating activities",),
    "cf_cap_expenditures": ("acq of fixed and intang", "capital expenditures"),
    "cf_cash_for_acquis_subsidiaries": ("cash for acq of subs",),
    "cf_nt_csh_rcvd_pd_for_acquis_div": ("net cash from acq and div",),
    "cf_other_investing_act_detailed": ("other investing activities",),
    "cf_cash_from_inv_act": ("cash from investing activities",),
    "cf_proc_fr_repurch_eqty_detailed": ("cash (repurchase) of equity",),
    "cf_incr_cap_stock": ("increase in capital stock",),
    "cf_decr_cap_stock": ("decrease in capital stock",),
    "cf_nt_csh_proc_pymt_debt": ("net cash from debt",),
    "cf_dvd_paid": ("dividends paid",),
    "cf_other_financing_act_excl_fx": ("other financing activities",),
    "cf_cash_from_fin_act": ("cash from financing activities",),
    "cf_free_cash_flow": ("free cash flow",),
}


class ROICProviderError(RuntimeError):
    """Raised when the data provider cannot return the requested research data."""


class ROICTickerNotFound(ROICProviderError):
    """Raised when the provider does not have data for the requested ticker."""


class ROICDataUnavailable(ROICProviderError):
    """Raised when the provider does not contain the requested annual data."""


class _AnnualTable:
    def __init__(
        self, years: list[int], rows: dict[str, dict[int, float | None]]
    ) -> None:
        self.years = years
        self.rows = rows


def _fiscal_year(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year if 1900 <= year <= 2200 else None


def _number(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
        return result if math.isfinite(result) else None
    cleaned = str(value).strip().replace(",", "").replace("$", "").replace("%", "")
    if not cleaned or cleaned in {"-", "--", "- -", "—", "–", "N/A", "nan", "NaN", "None"}:
        return None
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    if negative:
        cleaned = cleaned[1:-1]
    try:
        result = float(cleaned)
    except ValueError:
        return None
    if not math.isfinite(result):
        return None
    return -result if negative else result


def _text(element: Any) -> str:
    return " ".join(element.text_content().split())


def _normalize_label(value: str) -> str:
    label = re.sub(r"^\s*[+\-\u2212]\s*", "", value)
    label = label.replace("&", "and")
    return " ".join(label.lower().split())


def _table_rows(table: Any) -> list[list[str]]:
    rows: list[list[str]] = []
    for row in table.xpath(".//tr"):
        cells = row.xpath("./th|./td")
        if cells:
            rows.append([_text(cell) for cell in cells])
    return rows


def _year_columns(rows: list[list[str]]) -> dict[int, int]:
    for row in rows:
        columns: dict[int, int] = {}
        for index, cell in enumerate(row):
            match = _YEAR_PATTERN.fullmatch(cell.strip())
            if match:
                columns[index] = int(match.group(1))
        if columns:
            return columns
    return {}


def _annual_table(table: Any) -> _AnnualTable | None:
    rows = _table_rows(table)
    columns = _year_columns(rows)
    if not columns:
        return None

    as_of_row = next(
        (row for row in rows if row and _normalize_label(row[0]) == "as of date"),
        None,
    )
    valid_columns: dict[int, int] = {}
    today = date.today()
    for column, year in columns.items():
        if year > today.year:
            continue
        if as_of_row is not None and column < len(as_of_row):
            try:
                as_of = datetime.strptime(as_of_row[column], "%m/%d/%Y").date()
            except ValueError:
                as_of = None
            if as_of is not None and as_of > today:
                continue
        valid_columns[column] = year

    values_by_label: dict[str, dict[int, float | None]] = {}
    for row in rows:
        if not row:
            continue
        label = _normalize_label(row[0])
        if not label or label in {"customize view", "as of date"}:
            continue
        values_by_label[label] = {
            year: _number(row[column]) if column < len(row) else None
            for column, year in valid_columns.items()
        }
    return _AnnualTable(sorted(valid_columns.values()), values_by_label)


def _find_annual_table(
    tables: list[_AnnualTable], required_groups: tuple[tuple[str, ...], ...]
) -> _AnnualTable | None:
    for table in tables:
        labels = table.rows.keys()
        if all(any(alias in labels for alias in aliases) for aliases in required_groups):
            return table
    return None


def _value(
    table: _AnnualTable, year: int, aliases: tuple[str, ...]
) -> float | None:
    for alias in aliases:
        values = table.rows.get(_normalize_label(alias))
        if values is not None:
            return values.get(year)
    return None


def _records(
    table: _AnnualTable,
    field_aliases: dict[str, tuple[str, ...]],
    currency: str | None,
) -> list[dict[str, Any]]:
    return [
        {
            "period_type": "annual",
            "fiscal_year": year,
            "currency": currency,
            **{
                field: _value(table, year, aliases)
                for field, aliases in field_aliases.items()
            },
        }
        for year in table.years
    ]


def _parse_document(page: str, page_name: str) -> Any:
    try:
        document = html.fromstring(page)
    except (TypeError, ValueError) as error:
        raise ROICProviderError(f"ROIC.ai returned invalid {page_name} HTML.") from error
    if not document.xpath("//html"):
        raise ROICProviderError(f"ROIC.ai returned invalid {page_name} HTML.")
    return document


def _ttm_eps(document: Any) -> float | None:
    for table in document.xpath("//table"):
        rows = _table_rows(table)
        ttm_column = next(
            (
                index
                for row in rows
                for index, cell in enumerate(row)
                if cell.strip().upper() == "TTM"
            ),
            None,
        )
        if ttm_column is None:
            continue
        for row in rows:
            if not row or _normalize_label(row[0]) not in {
                "diluted eps, gaap",
                "diluted eps",
                "basic eps, gaap",
                "basic eps",
            }:
                continue
            if ttm_column < len(row):
                return _number(row[ttm_column])
    return None


def _extract_price(document: Any) -> tuple[float | None, str | None]:
    nodes = document.xpath('//*[@data-cy="company_header_price"]')
    if not nodes:
        return None, None
    price = _number(_text(nodes[0]))
    parent_text = _text(nodes[0].getparent())
    currency_match = re.search(r"\b([A-Z]{3})\b", parent_text)
    return price, currency_match.group(1) if currency_match else None


def _parse_pages(
    symbol: str, quote_page: str, financials_page: str
) -> dict[str, Any]:
    quote_document = _parse_document(quote_page, "company")
    financials_document = _parse_document(financials_page, "financial statements")
    overview_tables = [
        parsed
        for parsed in (
            _annual_table(table) for table in quote_document.xpath("//table")
        )
        if parsed is not None
    ]
    financial_tables = [
        parsed
        for parsed in (
            _annual_table(table) for table in financials_document.xpath("//table")
        )
        if parsed is not None
    ]

    overview = _find_annual_table(
        overview_tables,
        (("revenue per share",), ("book value per share",)),
    )
    if overview is None:
        raise ROICDataUnavailable(
            "ROIC.ai's public company page does not include annual per-share history."
        )

    income = _find_annual_table(
        financial_tables,
        (
            ("sales/revenue/turnover", "sales and services revenue", "revenue"),
            ("net income, gaap", "net income"),
        ),
    )
    balance = _find_annual_table(
        financial_tables,
        (("total assets",), ("total equity", "equity before minority interest")),
    )
    cash_flow = _find_annual_table(
        financial_tables,
        (("cash from operating activities",), ("free cash flow",)),
    )
    if income is None or balance is None or cash_flow is None:
        raise ROICDataUnavailable(
            "ROIC.ai's public financial page is missing an income, balance-sheet, "
            "or cash-flow table."
        )

    title = quote_document.xpath("string(//h1[1])").strip()
    if not title:
        raise ROICDataUnavailable("ROIC.ai's public company page has no company name.")
    page_text = _text(quote_document)
    listing_match = re.search(
        rf"\b([A-Z][A-Z0-9.-]{{0,9}}):{re.escape(symbol)}\b", page_text
    )
    exchange = listing_match.group(1) if listing_match else None
    price, price_currency = _extract_price(quote_document)
    currency_match = re.search(
        r"Currency:\s*([A-Z]{3})",
        _text(financials_document),
    )
    if currency_match is None:
        currency_match = re.search(
            r"Income Statement\s*\(\s*([A-Z]{3})\s*\)",
            _text(financials_document),
        )
    currency = currency_match.group(1) if currency_match else price_currency

    annual_years = sorted(set(income.years) | set(balance.years) | set(cash_flow.years))
    per_share_rows = {
        "book_val_per_sh": ("book value per share",),
    }
    profitability_rows = {
        "return_on_inv_capital": ("return on invested capital (%)",),
    }
    multiples_rows = {
        "average_price_earnings_ratio": (
            "average price/earnings ratio",
            "average p/e",
        ),
    }
    annual = {
        "income": _records(income, _INCOME_FIELDS, currency),
        "balance": _records(balance, _BALANCE_FIELDS, currency),
        "cash_flow": _records(cash_flow, _CASH_FLOW_FIELDS, currency),
        "per_share": _records(overview, per_share_rows, currency),
        "profitability": _records(overview, profitability_rows, currency),
        "multiples": _records(overview, multiples_rows, currency),
    }

    ticker = {
        "symbol": symbol,
        "name": title,
        "exchange": exchange,
        "identifier": f"{exchange}:{symbol}" if exchange else symbol,
    }
    warnings: list[str] = []
    if len(annual_years) < 11:
        warnings.append(
            f"ROIC.ai returned {len(annual_years)} annual periods; "
            "11 periods are needed for a 10-year growth rate."
        )
    return {
        "ticker": ticker,
        "annual": annual,
        "ttm": {"period_type": "ttm", "diluted_eps": _ttm_eps(quote_document)},
        "price": {"close": price, "currency": price_currency or currency},
        "warnings": warnings,
    }


class YFinanceProvider:
    def __init__(self, cache: CacheStore, cache_ttl_seconds: int) -> None:
        self.cache = cache
        self.cache_ttl_seconds = cache_ttl_seconds

    def close(self) -> None:
        return None

    @staticmethod
    def _df_to_year_map(df: Any) -> dict[int, dict[str, float | None]]:
        if df is None or getattr(df, "empty", True):
            return {}
        by_year: dict[int, dict[str, float | None]] = {}
        for col in df.columns:
            year = _fiscal_year(getattr(col, "year", col))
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
            raise ROICTickerNotFound("Enter a valid stock symbol.")

        cache_key = f"prospect:yfinance:v1:{normalized}"
        cached = self.cache.get(cache_key)
        if isinstance(cached, dict):
            return cached

        ticker_obj = yf.Ticker(normalized)
        try:
            info: dict[str, Any] = ticker_obj.info or {}
        except Exception as error:
            raise ROICProviderError(
                "Could not fetch company metadata from yfinance."
            ) from error

        inc_map = self._df_to_year_map(getattr(ticker_obj, "income_stmt", None))
        bal_map = self._df_to_year_map(getattr(ticker_obj, "balance_sheet", None))
        cf_map = self._df_to_year_map(getattr(ticker_obj, "cash_flow", None))

        if not inc_map or not bal_map or not cf_map:
            raise ROICDataUnavailable(
                f"yfinance returned incomplete annual financial statements for {normalized}."
            )

        currency = info.get("financialCurrency") or info.get("currency")
        price_currency = info.get("currency") or currency
        price = _number(info.get("currentPrice") or info.get("regularMarketPrice"))
        name = info.get("longName") or info.get("shortName") or normalized
        exchange = info.get("exchange")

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

            rev = self._pick(inc, "total revenue", "operating revenue")
            gp = self._pick(inc, "gross profit")
            op_inc = self._pick(inc, "operating income")
            net_inc = self._pick(inc, "net income")
            diluted_eps = self._pick(inc, "diluted eps")
            basic_eps = self._pick(inc, "basic eps")

            tot_assets = self._pick(bal, "total assets")
            tot_eq = self._pick(
                bal,
                "stockholders equity",
                "total equity gross minority interest",
            )
            lt_debt = self._pick(
                bal,
                "long term debt",
                "long term debt and capital lease obligation",
            )
            shares = self._pick(bal, "share issued", "ordinary shares number")

            ocf = self._pick(cf, "operating cash flow")
            capex = self._pick(cf, "capital expenditure")
            fcf = self._pick(cf, "free cash flow")
            if fcf is None and ocf is not None and capex is not None:
                fcf = ocf + capex if capex < 0 else ocf - capex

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
                    "is_gross_profit": gp,
                    "is_oper_income": op_inc,
                    "is_net_income": net_inc,
                    "diluted_eps": diluted_eps,
                    "eps": basic_eps,
                }
            )
            balance_recs.append(
                {
                    "period_type": "annual",
                    "fiscal_year": year,
                    "currency": currency,
                    "bs_tot_asset": tot_assets,
                    "bs_total_equity": tot_eq,
                    "bs_lt_borrow": lt_debt,
                    "bs_sh_out": shares,
                }
            )
            cash_flow_recs.append(
                {
                    "period_type": "annual",
                    "fiscal_year": year,
                    "currency": currency,
                    "cf_cash_from_oper": ocf,
                    "cf_cap_expenditures": capex,
                    "cf_free_cash_flow": fcf,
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

        eps_ttm = _number(info.get("trailingEps"))
        warnings: list[str] = []
        if len(years) < 11:
            warnings.append(
                f"yfinance returned {len(years)} annual periods; "
                "11 periods are needed for a 10-year growth rate."
            )

        result = {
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
        self.cache.set(cache_key, result, self.cache_ttl_seconds)
        return result


class ROICProvider:
    def __init__(
        self,
        cache: CacheStore,
        cache_ttl_seconds: int,
        client: httpx.Client | None = None,
        fallback: YFinanceProvider | None = None,
    ) -> None:
        self.cache = cache
        self.cache_ttl_seconds = cache_ttl_seconds
        self.client = client or httpx.Client(
            timeout=20,
            follow_redirects=True,
            headers={"Accept": "text/html"},
        )
        self.fallback = fallback or YFinanceProvider(cache, cache_ttl_seconds)

    def close(self) -> None:
        self.client.close()
        self.fallback.close()

    def get_prospect_data(self, symbol: str) -> dict[str, Any]:
        normalized = symbol.strip().upper()
        if not _SYMBOL_PATTERN.fullmatch(normalized):
            raise ROICTickerNotFound("Enter a valid stock symbol.")

        cache_key = f"prospect:roic_html:v1:{normalized}"
        cached = self.cache.get(cache_key)
        if isinstance(cached, dict):
            return cached

        try:
            encoded_symbol = quote(normalized, safe="-.")
            base_url = f"{ROIC_BASE}{encoded_symbol}"
            quote_page = self._get_page(base_url, normalized, is_quote=True)
            financials_page = self._get_page(
                f"{base_url}/financials", normalized, is_quote=False
            )
            result = _parse_pages(normalized, quote_page, financials_page)
            self.cache.set(cache_key, result, self.cache_ttl_seconds)
            return result
        except ROICTickerNotFound:
            raise
        except ROICProviderError:
            return self.fallback.get_prospect_data(normalized)

    def _get_page(self, url: str, symbol: str, is_quote: bool) -> str:
        try:
            response = self.client.get(url)
        except httpx.HTTPError as error:
            raise ROICProviderError("Could not connect to ROIC.ai.") from error

        if response.url.host not in {"www.roic.ai", "roic.ai"}:
            raise ROICProviderError("ROIC.ai redirected the request to another host.")
        if response.status_code == 403:
            raise ROICProviderError(
                "ROIC.ai returned HTTP 403 for its public page. "
                "The page is not available to this backend."
            )
        if response.status_code == 404:
            if is_quote:
                raise ROICTickerNotFound(
                    f"ROIC.ai could not find a public company page for {symbol}."
                )
            raise ROICDataUnavailable(
                f"ROIC.ai has no public financial-statements page for {symbol}."
            )
        if response.status_code == 429:
            raise ROICProviderError(
                "ROIC.ai rate-limited the page request; try again shortly."
            )
        if response.status_code >= 400:
            raise ROICProviderError(
                f"ROIC.ai returned an error (HTTP {response.status_code})."
            )
        return response.text