# Proofit

Personal English (LTR) swing-stock research app built from the supplied course
document and stock-selection spreadsheet. The design follows Analystick.

- **Home**: the most interesting matches of the daily screens, by theme.
- **Screener**: filters over the whole scanned market (about 3,200 stocks), with
  presets for momentum by gaps and by volume, and the 14 course setups.
- **Watchlists**: your own list, plus lists by course theme (short, low float,
  reverse split, IPO, buzz, bio) and sector, filled from the daily screens.
- **Stock page**: the course spreadsheet as a filled table, setups, charts, a
  trade plan with risk and reward and checks across your open trades, competitors, and optional AI analysis.
- **Knowledge**: the course by topic, with its examples and pictures.

It is an analysis tool, not investment advice.

## Daily scan

`backend/app/scanner.py` runs once for every completed US session. The server
checks every 15 minutes, and opening the site also starts a scan that is due.
It reads quotes for about 3,200 stocks, then candles for up to 1,700
relevant, and applies the rules of `backend/app/setups.py`. It takes about four
minutes locally. Nothing is scanned while the market is open. Results are kept
for 90 sessions in the `daily_screens` table. The table of the Screener is one
row in the cache, and each scan replaces it.

Yahoo Finance blocks the market query on Render, so the lists of the live site
come from a home computer. `backend/scripts/daily_scan.py` scans there and saves
to the database in `DATABASE_URL` from `.env`. The Windows task
`Proofit Daily Scan` starts it every day at 23:45 and 09:00 Israel time, and it
exits at once when the lists are already saved. The log is
`backend/data/daily-scan.log`. The `Daily market scan` GitHub workflow is manual.

Thresholds are in `backend/config/rules.yaml`. Values marked `PROPOSED` do not
come from the course and should be reviewed.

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

## Login

Every API path except the health check, the scan state and the login needs a
login. Users are in the `users` table of the database, with a bcrypt hash and
never the password itself. A login lasts 12 hours. To add a user or change a
password, run this from the project root. It uses `DATABASE_URL` from `.env`:

```powershell
backend\.venv\Scripts\python backend\scripts\set_login.py <email>
```

The API started from `.claude/launch.json` uses the local SQLite database, which
has its own users: set `$env:DATABASE_URL = ''` first to add one there.

## Course content

The Knowledge page reads the course from the database, behind the login. Its
source (`course.md` and `.webp` pictures) is in `backend/data/knowledge`, which
is not in Git, because the repository is public and the course is not. The
format is described in `backend/app/knowledge.py`. After a change, load it into
the database of `DATABASE_URL`:

```powershell
backend\.venv\Scripts\python backend\scripts\load_knowledge.py
```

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
The watchlist, trade plans, portfolio size and recent symbols of each
user are in the `user_data` table. The browser keeps only the login.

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
  swing analysis per the course.
- Course-derived thresholds are in `backend/config/rules.yaml`. Fields that
  cannot be verified are returned as `null` and shown as unavailable.
- Screen results are filter matches, not a score, probability, or trade signal.
  The trade plan is saved in the database for the user who is logged in.
