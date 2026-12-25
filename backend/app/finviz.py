from __future__ import annotations

import logging
import re
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.error import URLError
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import Request, urlopen

from .cache import CacheStore

LOGGER = logging.getLogger(__name__)
SYMBOL_PATTERN = re.compile(r"^[A-Z][A-Z0-9.-]{0,14}$")


class FinvizProviderError(RuntimeError):
    """Raised when Finviz data cannot be retrieved."""


class _PeersLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.peer_symbols: list[str] = []
        self._anchor_href = ""
        self._anchor_text: list[str] = []
        self._inside_anchor = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        self._inside_anchor = True
        self._anchor_href = dict(attrs).get("href") or ""
        self._anchor_text = []

    def handle_data(self, data: str) -> None:
        if self._inside_anchor:
            self._anchor_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag != "a" or not self._inside_anchor:
            return
        if "".join(self._anchor_text).strip().casefold() == "peers":
            query = parse_qs(urlparse(self._anchor_href).query)
            raw_symbols = query.get("t", [""])[0].split(",")
            self.peer_symbols = [symbol.strip().upper() for symbol in raw_symbols if symbol.strip()]
        self._inside_anchor = False


def parse_finviz_peer_symbols(symbol: str, html: str) -> list[str]:
    parser = _PeersLinkParser()
    parser.feed(html)
    peers = []
    seen = {symbol.strip().upper()}
    for candidate in parser.peer_symbols:
        if not SYMBOL_PATTERN.fullmatch(candidate) or candidate in seen:
            continue
        peers.append(candidate)
        seen.add(candidate)
        if len(peers) == 10:
            break
    return peers


class _SnapshotParser(HTMLParser):
    """Reads the label/value cells of the statistics tables on a stock page."""

    def __init__(self) -> None:
        super().__init__()
        self.cells: list[str] = []
        self._depth = 0
        self._text: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table" and (self._depth or "snapshot" in (dict(attrs).get("class") or "")):
            self._depth += 1
        elif tag == "td" and self._depth:
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._text is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._text is not None:
            self.cells.append(" ".join("".join(self._text).split()))
            self._text = None
        elif tag == "table" and self._depth:
            self._depth -= 1


def parse_finviz_snapshot(html: str) -> dict[str, str]:
    parser = _SnapshotParser()
    parser.feed(html)
    pairs = zip(parser.cells[::2], parser.cells[1::2])
    result: dict[str, str] = {}
    for label, value in pairs:
        if label and value and value != "-":
            result.setdefault(label, value)
    return result


class _ProfileParser(HTMLParser):
    """Reads name, sector, industry and exchange from the page header, and the company description."""

    LABELS = {"sec": "Sector", "industry": "Industry", "exch": "Exchange"}

    def __init__(self) -> None:
        super().__init__()
        self.found: dict[str, str] = {}
        self._description: list[str] | None = None
        self._name: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        names = values.get("class") or ""
        if tag == "a" and "quote-header_category" in names:
            group = parse_qs(urlparse(values.get("href") or "").query).get("f", [""])[0].split("_")[0]
            if group in self.LABELS and values.get("title"):
                self.found.setdefault(self.LABELS[group], str(values["title"]))
        elif tag == "h2" and "ticker-wrapper_company" in names:
            self._name = []
        elif tag == "div" and "quote_profile-bio" in names and "Description" not in self.found:
            self._description = []

    def handle_data(self, data: str) -> None:
        if self._description is not None:
            self._description.append(data)
        if self._name is not None:
            self._name.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "div" and self._description is not None:
            text = " ".join("".join(self._description).split())
            if text:
                self.found["Description"] = text
            self._description = None
        elif tag == "h2" and self._name is not None:
            name = " ".join("".join(self._name).split())
            if name:
                self.found["Company"] = name
            self._name = None


def parse_finviz_profile(html: str) -> dict[str, str]:
    parser = _ProfileParser()
    parser.feed(html)
    return parser.found


def _amount(value: str | None) -> float | None:
    """Turn 501.56B, 2.28% or 5,980,502 into a number."""
    match = re.fullmatch(r"(-?[\d,]*\.?\d+)([KMBT%]?)", (value or "").strip())
    if match is None:
        return None
    scale = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}.get(match.group(2), 1)
    return round(float(match.group(1).replace(",", "")) * scale, 4)


def _calendar_date(value: str | None) -> str | None:
    try:
        return datetime.strptime(value or "", "%b %d, %Y").date().isoformat()
    except ValueError:
        return None


def _next_report(value: str | None, today: date) -> str | None:
    """Finviz writes a report as 'Nov 02 AMC' with no year, and keeps showing a past one."""
    match = re.match(r"[A-Z][a-z]{2} \d{2}", value or "")
    if match is None:
        return None
    options = []
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            options.append(datetime.strptime(f"{match.group(0)} {year}", "%b %d %Y").date())
        except ValueError:
            continue
    closest = min(options, key=lambda day: abs((day - today).days), default=None)
    return closest.isoformat() if closest and closest >= today else None


def company_facts(snapshot: dict[str, str], today: date) -> dict[str, Any]:
    """Finviz statistics under the field names of the Yahoo profile. Unknown values are left out."""
    dividend = re.search(r"\(([\d.]+)%\)", snapshot.get("Dividend TTM") or "")
    sector = snapshot.get("Sector")
    facts = {
        "quote_type": "ETF" if snapshot.get("Asset Type") else "EQUITY" if snapshot.get("Market Cap") else None,
        "fund_category": snapshot.get("Category") if snapshot.get("Asset Type") else None,
        "name": snapshot.get("Company"),
        "exchange": snapshot.get("Exchange"),
        "sector": "Financial Services" if sector == "Financial" else sector,
        "industry": snapshot.get("Industry"),
        "summary": snapshot.get("Description"),
        "market_cap": _amount(snapshot.get("Market Cap")),
        "shares_outstanding": _amount(snapshot.get("Shs Outstand")),
        "float_shares": _amount(snapshot.get("Shs Float")),
        "shares_short": _amount(snapshot.get("Short Interest")),
        "short_percent_float": _amount(snapshot.get("Short Float")),
        "days_to_cover": _amount(snapshot.get("Short Ratio")),
        "trailing_pe": _amount(snapshot.get("P/E")),
        "forward_pe": _amount(snapshot.get("Forward P/E")),
        "trailing_eps": _amount(snapshot.get("EPS (ttm)")),
        "beta": _amount(snapshot.get("Beta")),
        "target_mean_price": _amount(snapshot.get("Target Price")),
        "profit_margin_percent": _amount(snapshot.get("Profit Margin")),
        "info_revenue_growth_percent": _amount(snapshot.get("Sales Q/Q")),
        "institutions_percent": _amount(snapshot.get("Inst Own")),
        "insiders_percent": _amount(snapshot.get("Insider Own")),
        "employees": _amount(snapshot.get("Employees")),
        # Finviz shows a dash for companies that pay nothing.
        "dividend_yield": float(dividend.group(1)) if dividend else 0.0 if snapshot.get("Market Cap") else None,
        "first_trade_date": _calendar_date(snapshot.get("IPO")),
        "next_earnings": _next_report(snapshot.get("Earnings"), today),
    }
    return {name: value for name, value in facts.items() if value is not None}


class FinvizProvider:
    def __init__(
        self,
        cache: CacheStore,
        peer_ttl_seconds: int,
        timeout_seconds: int = 10,
    ) -> None:
        self.cache = cache
        self.peer_ttl_seconds = peer_ttl_seconds
        self.timeout_seconds = timeout_seconds

    def get_peers(self, symbol: str) -> list[str]:
        normalized_symbol = symbol.strip().upper()
        if not SYMBOL_PATTERN.fullmatch(normalized_symbol):
            raise FinvizProviderError("The stock symbol is invalid.")

        cache_key = f"peers:finviz:v1:{normalized_symbol}"
        cached: Any = self.cache.get(cache_key)
        if isinstance(cached, list) and all(
            isinstance(item, str) and SYMBOL_PATTERN.fullmatch(item) for item in cached
        ):
            return cached

        peers, _snapshot = self._load_page(normalized_symbol)
        if not peers:
            raise FinvizProviderError(
                f"Finviz did not provide a peer list for {normalized_symbol}."
            )
        return peers

    def get_snapshot(self, symbol: str) -> dict[str, str]:
        """Statistics table of the stock page, such as Index and Volatility."""
        normalized_symbol = symbol.strip().upper()
        if not SYMBOL_PATTERN.fullmatch(normalized_symbol):
            raise FinvizProviderError("The stock symbol is invalid.")
        cached: Any = self.cache.get(f"snapshot:finviz:v3:{normalized_symbol}")
        if isinstance(cached, dict):
            return cached
        return self._load_page(normalized_symbol)[1]

    def _load_page(self, symbol: str) -> tuple[list[str], dict[str, str]]:
        """One request fills both caches."""
        html = self._fetch_html(f"https://finviz.com/stock?t={quote(symbol)}", symbol)
        peers, snapshot = parse_finviz_peer_symbols(symbol, html), parse_finviz_snapshot(html)
        if snapshot:
            snapshot |= parse_finviz_profile(html)
        if peers:
            self.cache.set(f"peers:finviz:v1:{symbol}", peers, self.peer_ttl_seconds)
        if snapshot:
            self.cache.set(f"snapshot:finviz:v3:{symbol}", snapshot, self.peer_ttl_seconds)
        return peers, snapshot

    def _fetch_html(self, url: str, lookup: str) -> str:
        request = Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; Proofit stock research)"},
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                return response.read(2_000_000).decode("utf-8", errors="replace")
        except (OSError, TimeoutError, URLError) as error:
            LOGGER.warning("Finviz lookup failed for %s: %s", lookup, error)
            raise FinvizProviderError(
                f"Finviz data is unavailable for {lookup}."
            ) from error
