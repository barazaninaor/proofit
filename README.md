# Proofit

Personal English (LTR) swing-stock research app built from the supplied course
document and stock-selection spreadsheet. It provides a watchlist/movers view,
a stock analysis card, and a course-criteria screener.

## Run locally (Windows)

From the project root:

```powershell
py -3.11 -m pip install -r requirements.txt
py -3.11 -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload
```

In another terminal:

```powershell
Set-Location frontend
npm.cmd install
npm.cmd run dev
```

Open the Vite URL (normally `http://localhost:5173`). The API is available at
`http://127.0.0.1:8000`; its OpenAPI page is at `http://127.0.0.1:8000/docs`.

## Render API with Neon

Configure the Render web service to use Python 3.11, build with
`pip install -r requirements.txt`, and start with
`uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT` from the repository
root. If the Render root directory is `backend`, use
`pip install -r ../requirements.txt` and
`uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Set `DATABASE_URL` to the
Neon connection string; the cache, weekly short-interest, and stock-universe
tables are created automatically. On startup, the backend synchronizes the S&P 500 constituents
into the Neon `stocks` table when the saved list is missing or was last updated
in a prior month; the list is also checked daily while the server is running.
Set `GEMINI_API_KEY` in Render's environment if Gemini analysis
is required. Do not put database URLs or API keys in GitHub files.
Growth estimates entered on the Prospect page are saved in the current
browser's local storage.

GitHub Pages is configured to call
`https://proofit-backend.onrender.com`. Render's free service may sleep between
requests; Neon keeps the database data persistent.

## Gemini analysis (optional)

Copy `.env.example` to `.env` and add a Gemini API key to `GEMINI_API_KEY`.
Keep the key in this backend-only file; do not put it in frontend code or share
it in chat. Restart the API after changing `.env`.
The original course documents are intentionally excluded from Git; place your
own course textbook `.docx` in the project root for Gemini analysis.

The backend uses only the approved Free Tier models: `gemini-4-hydrogen`,
`gemini-3.8-flash`, and `gemini-3.5-flash-lite`, in that order. `GEMINI_MODEL`
can select an approved first model, while `GEMINI_FALLBACK_MODELS` can adjust
the fallback order; unapproved models are ignored. Quota and temporary
availability errors automatically advance to the next model. The default
generation temperature is `0.15` and can be changed with
`GEMINI_TEMPERATURE` (from `0` to `2`).

Gemini analysis is generated only after you click its button. That request sends
the selected stock report, your saved research notes, and the complete supplied
course textbook to Google's Gemini API. Requests are stateless. The model
reviews every research-card section but must leave unsupported or missing
market facts unavailable. Without a key, the rest of the site still works.

## Prospect valuation

The Prospect page reads ROIC.ai's public company and financial-statement HTML
pages for the selected symbol only. Results are cached for 24 hours; no ROIC.ai
API key or bulk import is used. If ROIC.ai blocks a page request or omits a
statement, Prospect reports that data as unavailable instead of substituting
another source. The corrected spreadsheet calculations and valuation
thresholds are configured in `backend/config/rules.yaml`.

## GitHub Pages preview

The `Deploy frontend preview to GitHub Pages` workflow builds the React app and
deploys it to `https://barazaninaor.github.io/proofit/`. In the repository
settings, Pages must use **GitHub Actions** as its source. After changing that
setting, run the workflow once from the Actions tab to publish the current
build. GitHub Pages does not run FastAPI; stock data, screening, and Gemini
analysis require the backend. Run the app locally if those features are
unavailable in the Pages preview.

To confirm which Yahoo Finance fields are actually returned, run
`py -3.11 backend/scripts/validate_data_sources.py`.

## Data notes

- Yahoo Finance via `yfinance` is the initial, unofficial data provider. It may
  throttle requests and some company, event, or short-interest fields are
  unavailable for certain symbols.
- SQLite is used locally unless `DATABASE_URL` is set; hosted deployments use
  PostgreSQL for provider caches and weekly short-interest snapshots.
- Analysis and scans use completed daily candles only. Weekly charts use
  completed weekly candles; weekly is the default view.
- The chart follows the course's SMA preference, displays volume bars, relative
  volume, ATR, support/resistance, and prior-session pivots. EMA is not used for
  swing analysis per the course. VWAP and Fibonacci are shown as unavailable
  unless their required transaction-level data or verified anchors are present.
- Course-derived thresholds are in `backend/config/rules.yaml`. Fields that
  cannot be verified are returned as `null` and shown as unavailable.
- The Watchlists page includes your personal list, course-symbol industry
  views, and high-short-interest/low-float filters using course thresholds.
- Screen results are filter matches, not a score, probability, or trade signal.
  Manual planning notes are saved in the current browser's local storage.
