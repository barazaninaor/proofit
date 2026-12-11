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

Historical prices are used for technical indicators only after dropping an
in-progress daily candle. Yahoo's short-interest fields are point-in-time
snapshots; they are not a substitute for a complete historical short-interest
series. External providers such as FMP may be added later, but require a
separately configured API key and validation before use.
