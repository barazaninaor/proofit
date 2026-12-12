from __future__ import annotations

import math
from datetime import UTC, date, datetime
from statistics import mean
from typing import Any


def _number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _fiscal_year(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year if 1900 <= year <= 2200 else None


def cagr(start: float | None, end: float | None, periods: int) -> float | None:
    if start is None or end is None or start <= 0 or end <= 0 or periods <= 0:
        return None
    try:
        result = (end / start) ** (1 / periods) - 1
    except OverflowError:
        return None
    return result if math.isfinite(result) else None


def _annual_by_year(records: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    result: dict[int, dict[str, Any]] = {}
    for record in records:
        if record.get("period_type") not in (None, "annual"):
            continue
        year = _fiscal_year(record.get("fiscal_year"))
        if year is not None:
            result[year] = record
    return result


def _value(record: dict[str, Any], *fields: str) -> float | None:
    for field in fields:
        value = _number(record.get(field))
        if value is not None:
            return value
    return None


def _complete_tail(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    complete = [
        row
        for row in rows
        if all(
            row.get(field) is not None for field in ("bvps", "eps", "revenue", "fcf")
        )
    ]
    if not rows or not complete or complete[-1]["year"] != rows[-1]["year"]:
        return []
    tail = [complete[-1]]
    for row in reversed(complete[:-1]):
        if row["year"] != tail[-1]["year"] - 1:
            break
        tail.append(row)
    return list(reversed(tail))


def _growth_windows(
    values: list[float | None], periods: int | None, count: int
) -> dict[str, float | None]:
    def rate(window: int) -> float | None:
        if count < window + 1 or len(values) < window + 1:
            return None
        return cagr(values[-(window + 1)], values[-1], window)

    return {
        "long": rate(periods) if periods is not None else None,
        "g5": rate(5),
        "g3": rate(3),
        "g1": rate(1),
    }


def _contiguous_values(rows: list[dict[str, Any]], field: str) -> list[float | None]:
    tail: list[float | None] = []
    previous_year: int | None = None
    for row in reversed(rows):
        if row[field] is None:
            break
        year = row["year"]
        if previous_year is not None and year != previous_year - 1:
            break
        tail.append(row[field])
        previous_year = year
    return list(reversed(tail))


def _growth_pass(growth: dict[str, float | None], threshold: float) -> bool | None:
    applicable = [
        growth[key] for key in ("long", "g5", "g3") if growth[key] is not None
    ]
    if not applicable:
        return None
    return all(value >= threshold for value in applicable)


def _roic_averages(
    rows: list[dict[str, Any]], points: int, long_years: int
) -> dict[str, float | None]:
    def average(window: int) -> float | None:
        selected = rows[-window:] if window else []
        values = [row["roic"] for row in selected if row["roic"] is not None]
        return mean(values) if values else None

    return {
        "avg_long": average(min(points, long_years)),
        "avg_5": average(5) if points >= 5 else None,
        "avg_1": average(1) if points >= 1 else None,
    }


def _roic_pass(averages: dict[str, float | None], threshold: float) -> bool | None:
    applicable = [value for value in averages.values() if value is not None]
    if not applicable:
        return None
    return all(value >= threshold for value in applicable)


def _selected_window(points: int) -> tuple[str, int | None, bool]:
    if points >= 11:
        return "10Y", 10, False
    if points == 10:
        return "10Y", 9, False
    if 6 <= points <= 9:
        return "5Y", 5, False
    if points == 5:
        return "5Y", 4, True
    return "insufficient", None, False


STATEMENT_FIELDS: dict[str, list[tuple[str, str, tuple[str, ...], str]]] = {
    "income": [
        (
            "value",
            "Revenue",
            ("is_sales_revenue_turnover", "is_sales_and_services_revenues"),
            "number",
        ),
        (
            "value",
            "Cost of goods sold",
            ("is_cogs", "is_cog_and_services_sold"),
            "number",
        ),
        ("value", "Gross profit", ("is_gross_profit",), "number"),
        ("heading", "Operating expenses", (), "number"),
        ("value", "Operating expenses", ("is_operating_expn",), "number"),
        (
            "value",
            "Sales, general & administrative",
            ("is_sg_and_a_expense",),
            "number",
        ),
        (
            "value",
            "Research & development",
            ("is_operating_expenses_r_and_d",),
            "number",
        ),
        (
            "value",
            "Other operating items",
            ("is_other_operating_expenses", "is_other_oper_income"),
            "number",
        ),
        ("value", "Operating profit", ("is_oper_income",), "number"),
        ("heading", "Non-operating income", (), "number"),
        ("value", "Net interest expense", ("is_net_interest_expense",), "number"),
        (
            "value",
            "Other non-operating income",
            ("is_other_nonop_income_loss",),
            "number",
        ),
        ("value", "Pre-tax income", ("is_pretax_income",), "number"),
        ("value", "Income tax", ("is_inc_tax_exp",), "number"),
        (
            "value",
            "Minority interest",
            ("is_min_noncontrol_interest_credits",),
            "number",
        ),
        ("value", "Net income", ("is_net_income",), "number"),
        ("heading", "Per-share and share data", (), "number"),
        ("value", "EPS (basic)", ("eps",), "per_share"),
        ("value", "EPS (diluted)", ("diluted_eps",), "per_share"),
        ("value", "Shares (basic)", ("is_avg_num_sh_for_eps",), "number"),
        ("value", "Shares (diluted)", ("is_sh_for_diluted_eps",), "number"),
    ],
    "balance": [
        ("heading", "Assets", (), "number"),
        (
            "value",
            "Cash, equivalents & short-term investments",
            ("bs_c_and_ce_and_sti_detailed", "bs_cash_near_cash_item"),
            "number",
        ),
        (
            "value",
            "Accounts receivable",
            ("bs_accts_rec_excl_notes_rec", "bs_acct_note_rcv"),
            "number",
        ),
        ("value", "Inventories", ("bs_inventories",), "number"),
        (
            "value",
            "Other current assets",
            ("bs_other_current_assets_detailed",),
            "number",
        ),
        ("value", "Total current assets", ("bs_cur_asset_report",), "number"),
        (
            "value",
            "Investments",
            ("bs_lt_invest", "bs_long_term_investments"),
            "number",
        ),
        ("value", "Property, plant & equipment (net)", ("bs_net_fix_asset",), "number"),
        ("value", "Goodwill", ("bs_goodwill",), "number"),
        (
            "value",
            "Other intangible assets",
            ("bs_other_intangible_assets_detailed", "bs_disclosed_intangibles"),
            "number",
        ),
        (
            "value",
            "Other assets",
            ("bs_other_noncurrent_assets_detailed", "bs_other_assets_def_chrg_other"),
            "number",
        ),
        ("value", "Total assets", ("bs_tot_asset",), "number"),
        ("heading", "Liabilities & equity", (), "number"),
        ("value", "Accounts payable", ("bs_acct_payable",), "number"),
        (
            "value",
            "Accrued liabilities",
            ("bs_accrual", "bs_accrued_liabilities"),
            "number",
        ),
        (
            "value",
            "Short-term debt",
            ("bs_short_term_debt_detailed", "bs_st_borrow"),
            "number",
        ),
        (
            "value",
            "Current portion of capital leases",
            ("bs_st_capital_lease_obligations",),
            "number",
        ),
        ("value", "Deferred revenue (current)", ("bs_st_deferred_revenue",), "number"),
        (
            "value",
            "Other current liabilities",
            ("bs_other_current_liabs_detailed", "bs_other_current_liabs_sub_detailed"),
            "number",
        ),
        ("value", "Total current liabilities", ("bs_cur_liab",), "number"),
        ("value", "Long-term debt", ("bs_lt_borrow",), "number"),
        ("value", "Capital leases", ("bs_lt_capital_lease_obligations",), "number"),
        (
            "value",
            "Deferred revenue (long-term)",
            ("bs_lt_deferred_revenue",),
            "number",
        ),
        (
            "value",
            "Other liabilities",
            ("bs_other_noncurrent_liabs_detailed",),
            "number",
        ),
        ("value", "Total liabilities", ("bs_tot_liab",), "number"),
        ("value", "Retained earnings", ("bs_pure_retained_earnings",), "number"),
        ("value", "Paid-in capital", ("bs_add_paid_in_cap",), "number"),
        ("value", "Common stock", ("bs_common_stock",), "number"),
        (
            "value",
            "Accumulated other comprehensive income",
            ("bs_other_ins_res_to_shrhldr_eqy",),
            "number",
        ),
        (
            "value",
            "Minority interest",
            ("bs_minority_noncontrolling_interest",),
            "number",
        ),
        ("value", "Treasury stock", ("bs_amt_of_tsy_stock",), "number"),
        (
            "value",
            "Shareholders' equity",
            ("bs_eqty_bef_minority_int_detailed", "bs_total_equity"),
            "number",
        ),
        ("value", "Total liabilities & equity", ("bs_tot_liab_and_eqy",), "number"),
    ],
    "cash_flow": [
        ("heading", "Operating activities", (), "number"),
        ("value", "Net income", ("cf_net_inc",), "number"),
        ("value", "Depreciation & amortization", ("cf_depr_amort",), "number"),
        (
            "value",
            "Change in working capital",
            ("cf_chng_non_cash_work_cap",),
            "number",
        ),
        ("value", "Change in deferred tax", ("cf_def_inc_tax",), "number"),
        (
            "value",
            "Stock-based compensation",
            ("cf_stock_based_compensation",),
            "number",
        ),
        (
            "value",
            "Other operating adjustments",
            ("cf_other_non_cash_adj_less_detailed",),
            "number",
        ),
        ("value", "Cash from operations", ("cf_cash_from_oper",), "number"),
        ("heading", "Investing activities", (), "number"),
        ("value", "Capital expenditures", ("cf_cap_expenditures",), "number"),
        (
            "value",
            "Acquisitions",
            ("cf_cash_for_acquis_subsidiaries", "cf_nt_csh_rcvd_pd_for_acquis_div"),
            "number",
        ),
        (
            "value",
            "Other investing activities",
            ("cf_other_investing_act_detailed",),
            "number",
        ),
        ("value", "Cash from investing", ("cf_cash_from_inv_act",), "number"),
        ("heading", "Financing activities", (), "number"),
        (
            "value",
            "Net issuance / repurchase of common stock",
            (
                "cf_proc_fr_repurch_eqty_detailed",
                "cf_incr_cap_stock",
                "cf_decr_cap_stock",
            ),
            "number",
        ),
        ("value", "Net issuance of debt", ("cf_nt_csh_proc_pymt_debt",), "number"),
        ("value", "Cash paid for dividends", ("cf_dvd_paid",), "number"),
        (
            "value",
            "Other financing activities",
            ("cf_other_financing_act_excl_fx",),
            "number",
        ),
        ("value", "Cash from financing", ("cf_cash_from_fin_act",), "number"),
        ("heading", "Free cash flow", (), "number"),
        ("value", "Free cash flow", ("cf_free_cash_flow",), "number"),
    ],
}


def _statement(
    records: list[dict[str, Any]], kind: str, currency: str | None
) -> dict[str, Any]:
    by_year = _annual_by_year(records)
    years = sorted(by_year)
    rows: list[dict[str, Any]] = []
    for row_type, label, fields, value_type in STATEMENT_FIELDS[kind]:
        if row_type == "heading":
            rows.append({"label": label, "type": "heading", "values": {}})
            continue
        rows.append(
            {
                "label": label,
                "type": value_type,
                "values": {str(year): _value(by_year[year], *fields) for year in years},
            }
        )
    return {
        "periods": years,
        "rows": rows,
        "currency": currency,
        "units_note": "Amounts are shown in the reporting units returned by ROIC.ai.",
    }


def build_prospect(
    raw: dict[str, Any],
    settings: dict[str, Any],
    g_analyst: float | None = None,
    g_analyst_date: date | None = None,
) -> dict[str, Any]:
    if g_analyst is not None and not math.isfinite(g_analyst):
        raise ValueError("Analyst growth must be a finite number.")
    annual: dict[str, list[dict[str, Any]]] = raw.get("annual", {})
    mapped = {
        name: _annual_by_year(annual.get(name, []))
        for name in (
            "income",
            "balance",
            "cash_flow",
            "per_share",
            "profitability",
            "multiples",
        )
    }
    years = sorted({year for records in mapped.values() for year in records})
    history: list[dict[str, Any]] = []
    for year in years:
        income = mapped["income"].get(year, {})
        balance = mapped["balance"].get(year, {})
        cash_flow = mapped["cash_flow"].get(year, {})
        per_share = mapped["per_share"].get(year, {})
        profitability = mapped["profitability"].get(year, {})
        multiples = mapped["multiples"].get(year, {})
        equity = _value(balance, "bs_eqty_bef_minority_int_detailed", "bs_total_equity")
        preferred = _value(balance, "bs_pfd_eqty_and_hybrid_cptl") or 0.0
        shares = _value(balance, "bs_sh_out", "is_sh_for_diluted_eps")
        if shares is None:
            shares = _value(per_share, "bs_sh_out")
        bvps = _value(per_share, "book_val_per_sh")
        if bvps is None and equity is not None and shares is not None and shares > 0:
            bvps = (equity - preferred) / shares
        revenue = _value(
            income, "is_sales_revenue_turnover", "is_sales_and_services_revenues"
        )
        roic_percent = _value(profitability, "return_on_inv_capital")
        history.append(
            {
                "year": year,
                "bvps": bvps,
                "equity": equity,
                "eps": _value(income, "diluted_eps"),
                "revenue": revenue,
                "fcf": _value(cash_flow, "cf_free_cash_flow"),
                "roic": roic_percent / 100 if roic_percent is not None else None,
                "average_pe": _value(multiples, "average_price_earnings_ratio"),
                "long_term_debt": _value(balance, "bs_lt_borrow"),
                "shares": shares,
                "gross_profit": _value(income, "is_gross_profit"),
                "operating_profit": _value(income, "is_oper_income"),
                "net_income": _value(income, "is_net_income"),
                "currency": next(
                    (
                        record.get("currency")
                        for record in (
                            income,
                            balance,
                            cash_flow,
                            per_share,
                            profitability,
                            multiples,
                        )
                        if record.get("currency")
                    ),
                    None,
                ),
            }
        )

    complete_tail = _complete_tail(history)
    points = len(complete_tail)
    basis, window_periods, short_window = _selected_window(points)
    threshold = float(settings["big_five_threshold"])
    series = {
        key: [row.get(key) for row in complete_tail]
        for key in ("bvps", "eps", "revenue", "fcf")
    }
    growth = {
        key: _growth_windows(values, window_periods, points)
        for key, values in series.items()
    }
    growth_passes = {
        key: _growth_pass(values, threshold) for key, values in growth.items()
    }

    long_years = int(settings["roic_long_years"])
    roic_averages = _roic_averages(complete_tail, points, long_years)
    roic_averages["pass"] = _roic_pass(roic_averages, threshold)

    last_year = history[-1] if history else {}
    ltd_value = last_year.get("long_term_debt")
    ltd_missing = ltd_value is None
    ltd = 0.0 if ltd_missing else float(ltd_value)
    fcf = last_year.get("fcf")
    years_to_repay = ltd / fcf if fcf is not None and fcf > 0 else None
    debt_pass = (
        years_to_repay <= float(settings["max_debt_years"])
        if years_to_repay is not None
        else False
    )

    window_rows = (
        complete_tail[-(window_periods + 1) :] if window_periods is not None else []
    )
    historical_pe_values = [
        row["average_pe"]
        for row in window_rows
        if row["average_pe"] is not None and row["average_pe"] > 0
    ]
    historical_pe = mean(historical_pe_values) if historical_pe_values else None
    eps_ttm = _value(raw.get("ttm", {}), "diluted_eps")
    g_hist = growth["bvps"]["long"]
    g = (
        min(g_hist, g_analyst)
        if g_hist is not None and g_analyst is not None
        else g_hist
    )
    default_pe = float(settings["pe_factor"]) * g * 100 if g is not None else None
    if default_pe is not None and not math.isfinite(default_pe):
        default_pe = None
    pe = (
        min(default_pe, historical_pe)
        if default_pe is not None and historical_pe is not None
        else default_pe
    )
    sticker: float | None = None
    mos_price: float | None = None
    future_eps_value: float | None = None
    future_price_value: float | None = None
    reason: str | None = None
    if points < 5 or window_periods is None:
        reason = "insufficient_history"
    elif eps_ttm is None or eps_ttm <= 0:
        reason = "eps_unavailable_or_non_positive"
    elif g is None or g <= 0:
        reason = "growth_unavailable_or_non_positive"
    elif pe is None or pe <= 0:
        reason = "pe_unavailable_or_non_positive"
    else:
        years = int(settings["projection_years"])
        try:
            future_eps = eps_ttm * (1 + g) ** years
        except OverflowError:
            future_eps = None
        if future_eps is not None and math.isfinite(future_eps):
            future_price = future_eps * pe
            projected_price = (
                future_price / (1 + float(settings["minimum_return"])) ** years
            )
            if math.isfinite(future_price) and math.isfinite(projected_price):
                future_eps_value = future_eps
                future_price_value = future_price
                sticker = projected_price
                mos_price = sticker * float(settings["mos_factor"])
            else:
                reason = "projection_overflow"
        else:
            reason = "projection_overflow"

    price_data = raw.get("price", {})
    price = _number(price_data.get("close"))
    currency = next(
        (row["currency"] for row in reversed(history) if row.get("currency")),
        None,
    )
    price_currency = price_data.get("currency") or currency
    currency_mismatch = bool(
        currency and price_currency and currency.upper() != str(price_currency).upper()
    )
    flags: list[str] = []
    if g_analyst is None:
        flags.append("no_analyst")
    if historical_pe is None:
        flags.append("no_hist_pe")
    if ltd_missing:
        flags.append("ltd_missing")
    if short_window:
        flags.append("short_window")
    if currency_mismatch:
        flags.append("currency_mismatch")
    analyst_stale = bool(
        g_analyst is not None
        and g_analyst_date
        and (date.today() - g_analyst_date).days > int(settings["analyst_stale_days"])
    )
    if analyst_stale:
        flags.append("analyst_stale")

    if sticker is None:
        status = "na"
    elif currency_mismatch:
        status = "unavailable_currency_mismatch"
    elif price is None:
        status = "unavailable_price"
    elif price <= mos_price:
        status = "below_mos"
    elif price <= sticker:
        status = "between_mos_and_sticker"
    else:
        status = "above_sticker"

    roic_pass = roic_averages["pass"]
    available_growth_passes = [
        value for value in growth_passes.values() if value is not None
    ]
    rule1_pass = bool(
        roic_pass is True
        and len(available_growth_passes) == len(growth_passes)
        and all(available_growth_passes)
        and debt_pass
    )

    for index, row in enumerate(history):
        previous = history[index - 1] if index > 0 else None
        yoy: dict[str, float | None] = {}
        for field in ("bvps", "eps", "revenue", "fcf"):
            yoy[field] = (
                cagr(previous.get(field), row.get(field), 1)
                if previous and row["year"] == previous["year"] + 1
                else None
            )
        row["growth"] = yoy
        row["debt_years_to_repay"] = (
            row["long_term_debt"] / row["fcf"]
            if row["long_term_debt"] is not None
            and row["fcf"] is not None
            and row["fcf"] > 0
            else None
        )

    margin_rows: list[dict[str, Any]] = []
    for row in history:
        revenue = row["revenue"]
        gross = row["gross_profit"]
        operating = row["operating_profit"]
        net = row["net_income"]
        margin_rows.append(
            {
                "year": row["year"],
                "revenue": revenue,
                "gross_profit": gross,
                "operating_profit": operating,
                "net_income": net,
                "gross_margin": gross / revenue
                if gross is not None and revenue and revenue > 0
                else None,
                "operating_margin": operating / revenue
                if operating is not None and revenue and revenue > 0
                else None,
                "profit_margin": net / revenue
                if net is not None and revenue and revenue > 0
                else None,
            }
        )
    margin_growth: dict[str, dict[str, float | None]] = {}
    for field in (
        "revenue",
        "gross_profit",
        "operating_profit",
        "net_income",
        "gross_margin",
        "operating_margin",
        "profit_margin",
    ):
        values = _contiguous_values(margin_rows, field)
        margin_growth[field] = _growth_windows(values, window_periods, len(margin_rows))

    annual_data = raw.get("annual", {})
    statement_currency = currency
    statements = {
        "income": _statement(
            annual_data.get("income", []), "income", statement_currency
        ),
        "balance": _statement(
            annual_data.get("balance", []), "balance", statement_currency
        ),
        "cash_flow": _statement(
            annual_data.get("cash_flow", []), "cash_flow", statement_currency
        ),
    }

    return {
        "ticker": raw.get("ticker", {}),
        "source": "ROIC.ai",
        "as_of": datetime.now(UTC).isoformat(),
        "price": price,
        "currency": currency,
        "price_currency": price_currency,
        "points": points,
        "big_five_threshold": threshold,
        "basis": basis,
        "window_periods": window_periods,
        "flags": flags,
        "inputs": {
            "eps_ttm": eps_ttm,
            "g_hist": g_hist,
            "g_analyst": g_analyst,
            "g_analyst_source": "manual" if g_analyst is not None else None,
            "g_analyst_date": g_analyst_date.isoformat() if g_analyst_date else None,
            "g": g,
            "historical_pe": historical_pe,
            "default_pe": default_pe,
            "pe": pe,
            "minimum_return": float(settings["minimum_return"]),
            "future_eps": future_eps_value,
            "future_price": future_price_value,
        },
        "sticker": sticker,
        "mos_price": mos_price,
        "status": status,
        "reason": reason,
        "rule1_pass": rule1_pass,
        "big_five": {
            "roic": roic_averages,
            "equity": {**growth["bvps"], "pass": growth_passes["bvps"]},
            "eps": {**growth["eps"], "pass": growth_passes["eps"]},
            "sales": {**growth["revenue"], "pass": growth_passes["revenue"]},
            "fcf": {**growth["fcf"], "pass": growth_passes["fcf"]},
        },
        "debt": {
            "long_term_debt": ltd,
            "free_cash_flow": fcf,
            "years_to_repay": years_to_repay,
            "maximum_years": float(settings["max_debt_years"]),
            "pass": debt_pass,
            "flags": ["ltd_missing"] if ltd_missing else [],
        },
        "history": history,
        "margins": {"annual": margin_rows, "growth": margin_growth},
        "statements": statements,
        "warnings": raw.get("warnings", []),
    }
