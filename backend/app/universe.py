from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.error import URLError
from urllib.request import Request, urlopen

from .cache import CacheStore

LOGGER = logging.getLogger(__name__)
WIKIPEDIA_SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
TICKER_PATTERN = re.compile(r"^[A-Z][A-Z0-9-]{0,14}$")


class SP500SourceError(RuntimeError):
    """Raised when a reliable S&P 500 constituent list cannot be loaded."""


class _ConstituentsTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_table = False
        self._in_row = False
        self._cell_text: list[str] | None = None
        self._cells: list[str] = []
        self.rows: list[tuple[str, str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "table" and attributes.get("id") == "constituents":
            self._in_table = True
        elif self._in_table and tag == "tr":
            self._in_row = True
            self._cells = []
        elif self._in_row and tag in {"td", "th"}:
            self._cell_text = []

    def handle_data(self, data: str) -> None:
        if self._cell_text is not None:
            self._cell_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._cell_text is not None:
            text = re.sub(r"\[\d+\]", "", "".join(self._cell_text))
            self._cells.append(" ".join(text.split()))
            self._cell_text = None
        elif tag == "tr" and self._in_row:
            if len(self._cells) >= 3:
                ticker = self._cells[0].replace(".", "-").strip().upper()
                name, sector = self._cells[1], self._cells[2]
                if TICKER_PATTERN.fullmatch(ticker) and name and sector:
                    self.rows.append((ticker, name, sector))
            self._in_row = False
            self._cells = []
        elif tag == "table" and self._in_table:
            self._in_table = False


def parse_sp500_constituents(html: str, minimum_count: int = 450) -> list[tuple[str, str, str]]:
    parser = _ConstituentsTableParser()
    parser.feed(html)
    stocks = list(dict.fromkeys(parser.rows))
    tickers = [ticker for ticker, _name, _sector in stocks]
    if len(stocks) < minimum_count or len(set(tickers)) != len(tickers):
        raise SP500SourceError(
            f"The S&P 500 constituent page returned only {len(stocks)} valid stocks."
        )
    return stocks


def fetch_sp500_constituents(minimum_count: int = 450) -> list[tuple[str, str, str]]:
    request = Request(
        WIKIPEDIA_SP500_URL,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
            )
        },
    )
    try:
        with urlopen(request, timeout=20) as response:
            if response.status != 200:
                raise SP500SourceError(
                    f"Wikipedia returned HTTP {response.status} for the S&P 500 list."
                )
            html = response.read(5_000_000).decode("utf-8", errors="replace")
    except (OSError, TimeoutError, URLError) as error:
        raise SP500SourceError("Could not retrieve the S&P 500 constituent list.") from error
    return parse_sp500_constituents(html, minimum_count)


def sync_sp500_if_due(
    store: CacheStore,
    minimum_count: int = 450,
    now: datetime | None = None,
) -> bool:
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        raise ValueError("The S&P 500 sync time must include a timezone.")
    last_synced_at = store.get_universe_sync("sp500")
    if last_synced_at:
        previous_sync = datetime.fromisoformat(last_synced_at.replace("Z", "+00:00"))
        if (previous_sync.year, previous_sync.month) == (current_time.year, current_time.month):
            return False

    stocks = fetch_sp500_constituents(minimum_count)
    store.sync_sp500_stocks(
        stocks,
        current_time.astimezone(timezone.utc).isoformat(timespec="seconds"),
    )
    LOGGER.info("Synchronized %s S&P 500 constituents.", len(stocks))
    return True
