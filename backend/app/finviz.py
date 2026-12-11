from __future__ import annotations

import logging
import re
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

        html = self._fetch_html(
            f"https://finviz.com/stock?t={quote(normalized_symbol)}",
            normalized_symbol,
        )

        peers = parse_finviz_peer_symbols(normalized_symbol, html)
        if not peers:
            raise FinvizProviderError(
                f"Finviz did not provide a peer list for {normalized_symbol}."
            )
        self.cache.set(cache_key, peers, self.peer_ttl_seconds)
        return peers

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
