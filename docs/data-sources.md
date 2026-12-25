# Data sources

The initial provider is Yahoo Finance through `yfinance`. It is an unofficial
source, can be rate-limited, and does not guarantee complete or historically
stable fundamentals. The app must preserve missing values as unavailable and
must not infer a value from a missing response.

## Validation

Run `py -3.11 -m pip install -r requirements.txt`, then
`py -3.11 backend/scripts/validate_data_sources.py`. The script samples ten
large-cap, sector-diverse tickers and reports per-symbol field availability
without treating a missing field as zero. Re-run it when changing providers
or updating `yfinance`.

Fields checked:

- Daily OHLCV history: open, high, low, close, and volume.
- Company profile: name, exchange, security type, sector, and industry.
- Fundamentals: market cap, shares outstanding, float, short interest,
  short percentage of float, P/E ratios, and beta.
- Historical reference: 52-week high and low.
- Analysis details: quarterly revenue and net income, earnings announcement
  dates, market/sector ETF daily history, and analyst target price.

Historical prices are used for technical indicators only after dropping an
in-progress daily candle. Yahoo's short-interest fields are point-in-time
snapshots; they are not a substitute for a complete historical short-interest
series. Market and sector correlations are Pearson correlations of aligned,
completed adjusted daily close-to-close returns; the configured minimum number of
overlapping sessions must be available. Revenue and net-income growth compare
the latest reported quarter with the closest quarter from a year earlier.
Earnings reactions compare the previous completed close with the first
completed close after the announcement; this is descriptive historical data,
not a forecast. These analysis fields use separate caches and show as
unavailable when Yahoo Finance does not return enough data.

The allocation ceiling follows the source rule: up to 30% total exposure to a
single sector/ETF, with SPY, QQQ, and DIA index ETFs allowed up to 100%. The
app does not have a portfolio holdings ledger, so this is a ceiling and does
not calculate remaining capacity after existing positions. It is not a
per-stock allocation recommendation. External providers such as FMP may be
added later, but require a separately configured API key and validation.

## Daily screens

Finviz's `robots.txt` does not allow automated access to its screener pages, so
the app does not read them. The same kind of filters run through Yahoo's
screener for the whole US market (`backend/app/market_data.py`), and every
screen has a link that opens a similar screen in Finviz. The links are
approximate: Finviz has fixed steps, and some course rules have no Finviz filter.

Float and short interest are read per stock, only for stocks that already pass
the chart rules, and are cached for 48 hours. A stock whose value is missing
does not pass a screen that needs it.

## Course table

| Rows | Source |
| --- | --- |
| Price, volume, range, trend, gaps, candles, levels, Fibonacci | Completed Yahoo candles, calculated in `technicals.py` |
| Size, float, short, targets, reports, EPS, holders, insiders | Yahoo Finance |
| Index, competitors | Finviz stock page, cached for 24 hours |
| Size, float, short, target, sector and description, when Yahoo returns no profile | Finviz stock page; the row names its source |
| Acquisition and management | Keyword search in recent headlines only |
| Economic announcements (macro) | No free source connected; shown as N/A |
| Horizon, goals, entry, adjustments | Filled in by you in the trade plan |

ATR appears in two forms. The course formula is the 14-session range divided by
14; the usual formula averages the daily ranges and is several times larger. The
trade plan uses the usual one, because a stop based on the smaller number would
sit inside ordinary daily movement.

### Financial Modeling Prep (local site only)

With `FMP_API_KEY` in `.env`, stock pages add the next report with its
estimates, analyst targets and ratings, and the latest inflation, unemployment
and Fed rate. The FMP terms allow personal use only, so `fmp.py` is off on
Render, its answers stay in the local SQLite file, and they are not sent to
Gemini. The free plan covers mostly large companies (checked in December 2026:
PLTR and KO yes; UPST, HAE, MU and CRWV no) and allows 250 calls a day. News, insider trades
and the economic calendar need a paid plan.

## Peers and the Screener

Wikipedia's S&P 500 constituent table is synchronized into the `stocks` table
on startup when the list is missing or from a prior month, then checked daily
while the server remains running. Removed constituents remain in the database
but are no longer marked as active S&P 500 members. Finviz is the
peer-discovery source.

The Screener table comes from the daily scan: price, volume, gap, 52-week range
and averages from the Yahoo market query for every stock. Week, month, quarter
and daily range are known only for stocks whose candles the scan read, and
short interest and float only where the scan read company details. A missing
value stays empty, and a filter on it hides the stock. When the float is
unknown, the number of all shares is used as its upper limit.
