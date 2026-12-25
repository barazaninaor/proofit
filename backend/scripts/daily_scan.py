"""Run the daily scan on this computer and save the lists in the live site's database.

Yahoo Finance blocks the market query on the hosted server, but not on a home connection.
Windows Task Scheduler starts this script; see "Daily scan" in README.md.
"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.app import main as app  # noqa: E402
from backend.app.cache import SQLiteCache  # noqa: E402
from backend.app.market_data import market_is_open  # noqa: E402
from backend.app.screener import TABLE_KEY  # noqa: E402

LOGGER = logging.getLogger("daily_scan")


def run() -> int:
    if not app.database_url:
        LOGGER.error("DATABASE_URL is missing from .env, so there is nowhere to save the lists.")
        return 1
    if market_is_open():
        LOGGER.info("The market is open. The scan runs after the close.")
        return 0
    # Only the finished lists go to the remote database. Hundreds of small remote writes are slow.
    app.scanner.source.cache = SQLiteCache(ROOT / "backend" / "data" / "market_cache.sqlite3")
    try:
        session = app.scanner.source.last_session()
        table = app.cache.get(TABLE_KEY) or {}
        if app.cache.get_screen_sessions(1) == [session] and table.get("session") == session:
            LOGGER.info("The lists and the Screener table of %s are already saved.", session)
            return 0
        LOGGER.info("Scanning the session of %s.", session)
        LOGGER.info("Finished: %s", app.scanner.run())
    except Exception:
        LOGGER.exception("The scan failed.")
        return 1
    return 0


if __name__ == "__main__":
    log = ROOT / "backend" / "data" / "daily-scan.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[RotatingFileHandler(log, maxBytes=500_000, backupCount=1, encoding="utf-8")],
    )
    sys.exit(run())
