# Spec: Rule #1 (Phil Town) Module — Sticker Price, MOS and Big Five, powered by roic.ai

This document specifies how to build the Rule #1 valuation module on the site. It is based on:

- the user's workbook (`ANET.xlsm`, and the empty template `Deep_Analysis`);
- Phil Town's *Rule #1* (chapters 4–6 for the Big Five and debt, chapter 9 for the Sticker Price);
- the roic.ai API documentation (v3.0.0).

Section 3 lists the mistakes found in the Excel model. Everything after it describes the **corrected** method, which is what the site must implement.

Decisions already made by the user:

- **No growth cap** (the estimated growth rate is never capped).
- **If there is no 10-year history, compute from 5 years** (section 6).
- **All market and fundamental data comes from roic.ai** (personal, non-commercial use, few calls). The one gap is analyst growth estimates (section 2.4).

---

## 1. What the module computes

For every ticker:

1. **Big Five**: ROIC, equity (book value per share) growth, EPS growth, sales growth, free-cash-flow growth. Threshold: **≥ 10%**.
2. **Debt rule**: long-term debt ÷ free cash flow **≤ 3** years.
3. **Sticker Price**: the price that earns a 15% annual return over 10 years if the projections hold.
4. **MOS Price**: 50% of the Sticker Price.
5. **Status**: current price relative to MOS and Sticker.

---

## 2. Data source: roic.ai

### 2.1 Plan and history limits (this decides how much data you can get)

From the roic.ai pricing page (the copy I read was dated 2026-10-26; re-check before subscribing):

| Plan | Price | Requests/min | Annual history | Quarterly | Earnings calendar |
|------|-------|--------------|----------------|-----------|-------------------|
| Free | $0 | 5 | **2 years** | no | no |
| Individual | $29/mo | 300 | **5 years** | 20 quarters | no |
| Professional | $89/mo | unlimited | **40+ years** | 160+ quarters | yes |
| Enterprise | custom | unlimited | 40+ years | 160+ | yes (commercial-use API) |

Consequences for the module:

- **Free** gives at most 2 annual points. That is below the minimum of 5 (section 6), so every ticker would be `insufficient`.
- **Individual** gives at most **5 annual points**, which means at most **4 growth periods**. The "5-year" rule (section 6) is therefore the *normal* path on this plan, not an edge case.
- **Professional** is required for a true 10-year window.
- I did not read roic.ai's Terms of Service. The user states personal, non-commercial use; confirm that the plan's terms cover this.

### 2.2 Access

- Base URL `https://api.roic.ai`, all paths start with `/v3.0.0`.
- Use **Bearer authentication** (`Authorization: Bearer $ROIC_API_KEY`). Do **not** use `?apikey=` in production because it ends up in URLs and logs.
- The API key must live only on the server (environment variable). Never ship it to the browser.
- Identifiers are `EXCHANGE:SYMBOL`, e.g. `NASDAQ:ANET`. Resolve user input with `GET /v3.0.0/tickers/search?query=ANET`, then store the resolved identifier.
- List endpoints return `{ "data": [...], "next_page_url": ... }`. Default `limit` is 50 and the maximum is 100. Always follow `next_page_url` until it is `null`.
- Rate limit: HTTP `429` with a `Retry-After` header. Wait for that delay, then retry.
- Prices are end-of-day, not real-time.
- **Cache everything.** Statements change only when a company files (every 1–2 days after a filing at most). Suggested TTLs: statements/ratios/multiples 24 h, price 12–24 h. Per ticker a full refresh costs about 8 requests, so rate limits are not a problem on Individual or higher.

### 2.3 Field mapping

All of these endpoints share the same period shape and are keyed by `fiscal_year`. Use `period_type=annual` and `order=asc` for series. This shared key is what fixes the year-alignment bug in the Excel file (section 3, #1).

| Needed value | Endpoint (`/v3.0.0/…`) | Field |
|--------------|------------------------|-------|
| Revenue | `fundamental/income-statement/{id}` | `is_sales_revenue_turnover` |
| Diluted EPS (annual) | `fundamental/income-statement/{id}` | `diluted_eps` |
| **EPS TTM** | same, with `period_type=ttm`, latest record | `diluted_eps` |
| Book value per share (BVPS) | `fundamental/per-share/{id}` | `book_val_per_sh` |
| Equity (absolute, for display) | `fundamental/balance-sheet/{id}` | `bs_eqty_bef_minority_int_detailed` (fallback `bs_total_equity`) |
| Preferred equity (subtract if present) | `fundamental/balance-sheet/{id}` | `bs_pfd_eqty_and_hybrid_cptl` |
| Shares outstanding | `fundamental/balance-sheet/{id}` | `bs_sh_out` |
| Long-term debt | `fundamental/balance-sheet/{id}` | `bs_lt_borrow` (+ optionally `bs_lt_capital_lease_obligations`) |
| Free cash flow | `fundamental/cash-flow/{id}` | `cf_free_cash_flow` (= operating cash flow + capex, capex is negative) |
| ROIC (annual, **in percent**, divide by 100) | `fundamental/ratios/profitability/{id}` | `return_on_inv_capital` |
| Average P/E per fiscal year | `fundamental/multiples/{id}` | `average_price_earnings_ratio` |
| Reporting currency / price currency | any of the above | `currency`, `price_currency` |
| Current price | Stock Prices → Latest price (see docs; confirm the exact path in the OpenAPI spec at `/api/docs/openapi`) | close |

Notes:

- **Historical PE is available from roic.ai** (`average_price_earnings_ratio`, one value per fiscal year), so Yahoo Finance is not needed for it.
- Use FCF in absolute dollars for growth, not `free_cash_flow_per_sh`.
- `null` means "not reported". Treat a missing `bs_lt_borrow` as 0 and set a flag (companies without debt often have nothing there).
- I verified field names from the docs; I have **not** called the API with a key. Run one real request per endpoint for `NASDAQ:ANET` before building on this mapping.
- Data is standardized and the API keeps only the latest restated version of each period.

### 2.4 What roic.ai does **not** provide: analyst growth estimates

Town's method takes the **lower** of the historical growth rate and the analysts' 5-year growth estimate. roic.ai has no long-term (5-year) analyst growth field. Its Earnings Calendar only carries per-quarter consensus EPS and revenue estimates, and only on the Professional plan, so you cannot derive a 5-year growth rate from it.

**Zacks is the chosen source.** Zacks publishes a per-stock "Estimated Long-Term EPS Growth Rate", the consensus 3–5 year EPS growth estimate. It appears in the "EPS Information" block of the stock's page at `https://www.zacks.com/stock/research/{TICKER}/company-reports` (for ANET it showed 17.20 in the copy I read, which was a cached snapshot from September 2024, so the live value will differ). Zacks is also the source the book itself names for analyst estimates (chapter 9).

Implement `g_analyst = zacks_ltg / 100` as an input with this priority:

1. **A value the user entered manually** on the stock page (stored per ticker with a date). This is the default path, and the field is pre-filled with the last stored value. Typing a number from the Zacks page takes seconds and avoids any scraping question.
2. **Optional automated fetch** of that single field from the Zacks page, only on demand (a "Refresh analyst growth" button, one ticker at a time, cached for at least 7 days, never in bulk or on a schedule). Before enabling it, read Zacks' Terms of Use: I did not find an official free Zacks API, and automated access to the website may not be allowed. The page is plain HTML, but its layout can change, so parse defensively and treat any parse failure as "no value".
3. **Nothing**: use `g = g_hist` and show the flag `no_analyst` ("not cross-checked with analysts").

Store `g_analyst`, `g_analyst_source` (`manual` / `zacks`) and `g_analyst_date`. Show the date in the UI and flag a value older than 120 days as `analyst_stale`.

The Zacks figure is a mean estimate over a vague "3–5 years" horizon, which is close to, but not exactly, Town's "next five years" analyst estimate. Use it as is, and show the source next to the number.

---

## 3. Review of the Excel model: errors and fixes

| # | Severity | Where | Problem | Fix on the site |
|---|----------|-------|---------|-----------------|
| 1 | **Critical** | `Analysis!B2:L51`, every `VLOOKUP` | **Years are misaligned.** The Balance Sheet sheet runs 2014→2024 (no TTM). The Income Statement and Cash Flow sheets run 2015→2024 plus a **TTM** column. All lookups use the same column index, so the column labelled "2014" has 2014 equity but 2015 EPS, revenue, FCF and shares, and the column labelled "2024" mixes FY2024 equity with **TTM** EPS/revenue/FCF. BVPS divides one year's equity by another year's shares, and every growth window is shifted. | Join all series on `fiscal_year`. TTM never enters the historical series. |
| 2 | High | `M4:O10` (`RATE(9…)`, `RATE(4…)`, `RATE(2…)`) | Wrong number of periods. "5 years" uses 4 periods and "3 years" uses 2. In the book an N-year growth rate has N periods (Garmin: "six-year equity growth", 1998→2004). | `CAGR = (end/start)^(1/N) − 1` with N = 5, 3, 1 (and the long window from section 6). |
| 3 | High | `M4:M10`, label "10 Years" | Computes 9 periods (10 data points) but is labelled 10. | Explicit window rule in section 6. |
| 4 | **Critical** | `B42 = M4` | The Sticker Price growth rate is just 10-year BVPS growth. Town uses the **lower** of historical equity growth and the analysts' estimate. | `g = min(g_hist, g_analyst)` (section 7, step 4). |
| 5 | **Critical** | `B43 = B42*200` | Future PE is always 2×g. Town uses the **lower** of 2×g and the historical average PE. For ANET this gives a PE of 61 with no sanity check. | `pe = min(2·g·100, hist_pe)` (section 7, step 6). |
| 6 | Medium | `B46 = FV(M4,…)` | Reads `M4` directly instead of `B42`, so changing the growth input has no effect on the price. | One final `g` feeds every step. |
| 7 | High | `A14:L14` "Cash to Long-Term Debt ratio" | Mislabelled and inverted (`FCF/LTD`). The book's rule is **LTD ÷ FCF ≤ 3** (debt repayable from three years of FCF). | Section 8. |
| 8 | Medium | `A13:L13` | `#N/A`: the balance sheet has no "Long-Term Debt" row (ANET has none). | Missing → 0 with flag. |
| 9 | High | missing | **No ROIC.** Town calls it the most important number (≥ 10% for the 10-, 5- and 1-year averages). | Section 5.1. |
| 10 | Medium | missing | **No historical PE**, so the `min` in #5 cannot be applied. | `average_price_earnings_ratio` from roic.ai. |
| 11 | Medium | `B5:L5` (`SUBSTITUTE(…,"$","")`) | EPS is stored as text (`'0.10'`). | Numeric only. |
| 12 | Medium | `B41 = L5` | "Current EPS" is TTM only by accident (last column of the IS sheet is TTM). | Explicit `eps_ttm`. |
| 13 | Low | `B3:L3` | BVPS uses weighted-average basic shares. | roic.ai `book_val_per_sh` (or equity ÷ `bs_sh_out`). |
| 14 | Low | `B56:L56` (`EPS*10`) | Unexplained ×10 chart helper. | Not ported; chart EPS directly. |
| 15 | Medium | all `RATE(…)` | No handling for zero/negative values (`#NUM!`). The book (GM example): negative numbers → growth 0 / fail. | `CAGR` returns `null` for non-positive endpoints; counts as a failed criterion. |
| 16 | Info | `Stock ID!A15` | The verdict only compares price to MOS. | Three-state status (section 7). |

### Impact on ANET (numbers from the workbook's own data)

| Metric | Excel | Corrected | Check |
|--------|-------|-----------|-------|
| EPS growth, 5 periods | 40.1% | **27.2%** | FINVIZ sheet: 27.37% |
| EPS growth, 3 periods | 24.1% | **50.1%** | FINVIZ sheet: 50.09% |
| Sales growth, 5 periods | 28.2% | **23.8%** | FINVIZ sheet: 23.77% |
| Sales growth, 3 periods | 16.5% | **33.4%** | FINVIZ sheet: 33.43% |
| BVPS growth, 9 periods | 30.7% | **30.1%** | |
| Growth used for Sticker | 30.7% | **20.26%** | min(30.1%, analysts 20.26%) |
| Future PE | 61.3 | **40.5** | default PE, before the historical-PE `min` |
| Sticker Price | 559.1 | **≈ 161.0** | ceiling: a lower historical PE lowers it |
| MOS Price | 279.5 | **≈ 80.5** | |

With the workbook's price of 131.06, the Excel said "undervalued, you should buy". After the fixes the price is **above the MOS price and below the Sticker Price**. Four of four growth rates now match FINVIZ, which confirms the alignment fix.

---

## 4. Data normalization

1. For each ticker fetch annual series from the six endpoints in 2.3, sorted ascending by `fiscal_year`.
2. Build one row per `fiscal_year`:
   `{fy, bvps, eps, revenue, fcf, roic, avg_pe, ltd, equity, shares, currency, price_currency}`.
3. A row is **complete** if `bvps`, `eps`, `revenue` and `fcf` are all present. `points` = length of the longest run of **consecutive** complete fiscal years ending at the latest year.
4. Fetch `eps_ttm` separately (`period_type=ttm`). Check on your plan that TTM is returned; if not, use the sum of the last 4 quarters (needs Individual or higher) or, as a last resort, the latest FY EPS with the flag `eps_is_fy`.
5. TTM and partial years never go into growth calculations.
6. If `currency != price_currency` (ADRs), set `currency_mismatch` and either use the primary listing identifier or hide the status (EPS and price would be in different currencies).

---

## 5. Big Five

### 5.1 ROIC
- Series: `return_on_inv_capital / 100` per fiscal year.
- Show three averages: **long** (last `min(points, 10)` years), **5** (last 5 points), **1** (last year).
- Pass: every shown average ≥ 10%. A rising or stable trend is better (the book wants ROIC "going up or holding").

### 5.2 Growth rates (equity/BVPS, EPS, sales, FCF)

```
CAGR(start, end, N) = (end / start)^(1/N) − 1
```
- `start` and `end` are full fiscal-year values.
- `null` if `start ≤ 0` or `end ≤ 0` (a failed criterion, as in the book's GM example).
- Columns: **long** (the window chosen in section 6), **5**, **3**, **1** periods. If the data is too short for a column, show it as n/a.
- Pass: ≥ 10% in all available columns. One weak 1-year value does not fail the stock (the book: one mediocre year doesn't bruise the long-term numbers), but color it red.
- Priority from the book: **Equity > EPS > Sales > FCF**. FCF is the least important, and an extreme FCF growth rate should be treated with suspicion.

### 5.3 Consistency (my heuristic, not from the book)
Set `inconsistent = true` if EPS or BVPS declines in more than one year inside the window. Informational only.

### 5.4 Overall flag
`rule1_pass = ROIC pass AND all four growth rows pass AND debt pass`. If a stock fails, still show the numbers, but show no "buy zone" badge.

---

## 6. 10-year vs 5-year window (the 5-year fallback)

Choose the window **once per ticker** from `points` (consecutive complete annual rows):

| `points` | Growth periods `N` | Label | Notes |
|----------|-------------------|-------|-------|
| ≥ 11 | 10 | `10Y` | |
| 10 | 9 | `10Y` | The book's convention: "ten years of numbers" gives a 9-period rate. |
| 6–9 | 5 | `5Y` | **Fallback**: no 10-year data. |
| 5 | 4 | `5Y` | Fallback with exactly 5 years of data (what the Individual plan returns). Set flag `short_window`. |
| < 5 | none | `insufficient` | No Sticker Price. |

The chosen `N` drives:
- `g_hist` (BVPS growth over `N` periods);
- the historical PE (average of `average_price_earnings_ratio` over the same window);
- the "long" ROIC average and the "long" growth column.

The forward projection is **always 10 years** (Town's 10-10 rule). Only the look-back changes. Show a visible badge "based on 5 years" whenever the label is `5Y`.

---

## 7. Sticker Price and MOS

Config (not hard-coded):

```
MIN_RETURN = 0.15   # minimum annual return
YEARS      = 10     # projection horizon
MOS_FACTOR = 0.5    # 50% margin of safety
PE_FACTOR  = 2      # default PE = 2 x growth (in percent)
# No growth cap, by decision.
```

Steps:

1. `eps0 = eps_ttm`. If `eps0 ≤ 0`: no Sticker (`reason = "EPS<=0"`).
2. `g_hist = CAGR(BVPS_start, BVPS_end, N)` (equity/BVPS growth is the primary driver in the book; EPS, sales and FCF growth are shown for confirmation).
3. `g_analyst`: optional (section 2.4).
4. `g = min(g_hist, g_analyst)`; if `g_analyst` is missing, `g = g_hist` with flag `no_analyst`. If `g ≤ 0`: no Sticker.
5. `eps10 = eps0 × (1 + g)^10`
6. `default_pe = 2 × g × 100`; `hist_pe` = mean of `average_price_earnings_ratio` (positive values only) over the window; `pe = min(default_pe, hist_pe)`. If `hist_pe` is missing: `pe = default_pe` with flag `no_hist_pe`.
7. `price10 = eps10 × pe`
8. `sticker = price10 / (1 + MIN_RETURN)^10` (equivalent to Excel `PV(0.15, 10, , -price10)`)
9. `mos_price = sticker × MOS_FACTOR`

Status:

| Condition | Status |
|-----------|--------|
| `price ≤ mos_price` | Below MOS |
| `mos_price < price ≤ sticker` | Between MOS and Sticker |
| `price > sticker` | Above Sticker |
| no Sticker | N/A, with reason |

### Reference implementation (Python)

```python
from statistics import mean

MIN_RETURN, YEARS, MOS_FACTOR, PE_FACTOR = 0.15, 10, 0.5, 2

def cagr(start, end, n):
    if start is None or end is None or n <= 0 or start <= 0 or end <= 0:
        return None
    return (end / start) ** (1 / n) - 1

def pick_window(points):
    if points >= 11: return 10, "10Y"
    if points == 10: return 9, "10Y"
    if points >= 6:  return 5, "5Y"
    if points == 5:  return 4, "5Y"      # 5 years of data = 4 periods
    return None, None

def hist_pe(rows, n):
    vals = [r["avg_pe"] for r in rows[-(n + 1):] if r.get("avg_pe") and r["avg_pe"] > 0]
    return mean(vals) if vals else None

def sticker_price(rows, eps_ttm, g_analyst=None):
    """rows: complete annual rows, ascending by fiscal year, no TTM.
       Each row: {fy, bvps, eps, revenue, fcf, roic, avg_pe, ltd}"""
    n, basis = pick_window(len(rows))
    if n is None:
        return {"reason": "insufficient data"}
    flags = ["short_window"] if len(rows) == 5 else []
    if eps_ttm is None or eps_ttm <= 0:
        return {"basis": basis, "flags": flags, "reason": "EPS<=0"}
    g_hist = cagr(rows[-(n + 1)]["bvps"], rows[-1]["bvps"], n)
    if g_hist is None:
        return {"basis": basis, "flags": flags, "reason": "BVPS growth undefined"}
    if g_analyst is None:
        g = g_hist
        flags.append("no_analyst")
    else:
        g = min(g_hist, g_analyst)
    if g <= 0:
        return {"basis": basis, "flags": flags, "reason": "g<=0"}
    eps10 = eps_ttm * (1 + g) ** YEARS
    default_pe = PE_FACTOR * g * 100
    hpe = hist_pe(rows, n)
    if hpe is None:
        pe = default_pe
        flags.append("no_hist_pe")
    else:
        pe = min(default_pe, hpe)
    sticker = eps10 * pe / (1 + MIN_RETURN) ** YEARS
    return {"basis": basis, "g_hist": g_hist, "g": g, "pe": pe, "hist_pe": hpe,
            "sticker": sticker, "mos": sticker * MOS_FACTOR, "flags": flags}
```

---

## 8. Debt rule

```
debt_years = LongTermDebt / FCF_latest      (latest full fiscal year)
pass       = debt_years <= 3
```
- `LongTermDebt` missing → 0 with flag `ltd_missing`.
- `FCF ≤ 0` with debt > 0 → fail. `FCF ≤ 0` with no debt → pass, with a note.
- Short-term debt is not counted (the book: don't worry much about short-term debt).

---

## 9. Test vectors

**Vector 1 (from the book, Harley-Davidson, early 2000):** `eps0 = 0.89`, `g = 24%`, `pe = 46` (historical PE lower than default 48), 15%, 10 years.

| Step | Expected |
|------|----------|
| Future EPS | ≈ 7.65 |
| Future price | ≈ 351.86 |
| **Sticker** | **≈ 86.97** |
| **MOS** | **≈ 43.49** |

**Vector 2 (ANET, numbers from the user's workbook; roic.ai values will differ slightly because the data is standardized differently):** `eps_ttm = 2.54`, `g_hist ≈ 30.07%` (9 periods), `g_analyst = 20.26%` → `g = 20.26%`, default PE ≈ 40.5, future EPS ≈ 16.07, future price ≈ 651, **Sticker ≈ 161.0, MOS ≈ 80.5**, with `no_hist_pe` set when no historical PE is supplied.

**Vector 3 (window selection):** `points` = 12 → (10, `10Y`); 10 → (9, `10Y`); 7 → (5, `5Y`); 5 → (4, `5Y`, `short_window`); 4 → `insufficient`.

**Edge tests:** negative EPS; negative starting equity; `FCF ≤ 0` with and without debt; missing analyst growth; missing historical PE; a gap in the middle of the fiscal-year series (only the latest consecutive run counts); an ADR with `currency != price_currency`.

---

## 10. Storage and API shape (suggestion)

Tables: `rule1_annual(ticker, fiscal_year, bvps, eps, revenue, fcf, roic, avg_pe, ltd, equity, shares, currency, price_currency, fetched_at)`, `rule1_inputs(ticker, eps_ttm, g_analyst, g_analyst_source, g_analyst_date)`, `rule1_result(ticker, computed_at, json)`.

```json
{
  "ticker": "NASDAQ:ANET",
  "price": 131.06,
  "basis": "10Y",
  "window_periods": 9,
  "flags": ["no_hist_pe"],
  "inputs": { "eps_ttm": 2.54, "g_hist": 0.3007, "g_analyst": 0.2026, "g": 0.2026,
              "hist_pe": null, "default_pe": 40.52, "pe": 40.52, "min_return": 0.15 },
  "sticker": 161.0,
  "mos_price": 80.5,
  "status": "between_mos_and_sticker",
  "big_five": {
    "roic":   { "avg_long": null, "avg_5": null, "avg_1": null, "pass": null },
    "equity": { "long": 0.301, "g5": 0.274, "g3": 0.348, "g1": 0.364, "pass": true },
    "eps":    { "long": 0.412, "g5": 0.272, "g3": 0.501, "g1": 0.352, "pass": true },
    "sales":  { "long": 0.266, "g5": 0.238, "g3": 0.334, "g1": 0.195, "pass": true },
    "fcf":    { "long": 0.369, "g5": 0.312, "g3": 0.569, "g1": 0.838, "pass": true }
  },
  "debt": { "ltd": 0, "fcf": 3975, "years_to_repay": 0, "pass": true, "flags": ["ltd_missing"] }
}
```
(ROIC is `null` here because the workbook has no historical ROIC; the site fills it from roic.ai.)

---

## 11. UI

**Stock page, "Rule #1" tab**
1. Header: ticker, price, Sticker, MOS Price, status badge, window badge (`10Y` / `5Y`), flag chips (`no_hist_pe`, `no_analyst`, `ltd_missing`, `short_window`, `currency_mismatch`).
2. Big Five table: rows ROIC, Equity, EPS, Sales, FCF; columns long / 5 / 3 / 1. Green ≥ 10%, red below, grey for n/a.
3. Debt row: years to repay vs the limit of 3.
4. Sticker calculator panel: every input with its source, and manual overrides for `g`, `g_analyst`, `pe`, `min_return`, recomputed live like the Excel sheet. This is also where the user enters `g_analyst`.
5. Per-year history table with year-over-year growth rows (like the Analysis sheet).
6. Bar charts by year: BVPS, EPS, Revenue, FCF (and long-term debt).

**Screener:** columns/filters: `rule1_pass`, `debt_pass`, `price / sticker`, `price ≤ mos`, window label; default sort by `price / sticker` ascending.

**Optional:** the Margins sheet from `Deep_Analysis` (gross/operating/profit margins and their growth) is extra analysis, not part of Rule #1; it can be a separate tab.

---

## 12. Edge cases

- **Banks / financials:** FCF and long-term debt are not meaningful (`cf_cap_expenditures` can be null). Mark the debt rule `not_applicable`.
- **Splits and buybacks:** use the per-share fields roic.ai provides; also show absolute equity next to BVPS, because buybacks can lift BVPS while equity barely grows (the book's GM example).
- **Fiscal years differ from calendar years:** always key on `fiscal_year`.
- **New listings (< 5 annual points):** `insufficient`. The book sends such companies to the "Risky Biz" bucket, not to Rule #1.
- **Restatements:** the API returns the latest restated values, so numbers can move between refreshes.
- **Disclaimer in the UI:** this is a valuation aid built on historical numbers and (optional) analyst estimates, not a guarantee of returns.

---

## 13. Not verified / open items

1. The API was **not** called with a real key. Field names come from the documentation; run one request per endpoint for `NASDAQ:ANET` before coding against them.
2. Whether `period_type=ttm` is available on the Individual plan.
3. The exact path of the Latest Price endpoint (take it from the OpenAPI spec).
4. Whether roic.ai's `return_on_inv_capital` matches Town's ROIC closely enough (compare a couple of tickers against the roic.ai website).
5. roic.ai's Terms of Service (personal use) were not read.
6. The source for `g_analyst` (manual entry vs Yahoo Finance) needs a decision.
