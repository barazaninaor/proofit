from backend.app.finviz import (
    FinvizProvider,
    parse_finviz_peer_symbols,
)


class MemoryCache:
    def __init__(self) -> None:
        self.values = {}

    def get(self, key: str):
        return self.values.get(key)

    def set(self, key: str, payload, ttl_seconds: int) -> None:
        self.values[key] = payload

    def save_short_snapshot(self, *args, **kwargs) -> None:
        raise AssertionError("Peer lookup must not write short-interest snapshots.")


def test_parse_finviz_peer_symbols_excludes_current_symbol_and_duplicates() -> None:
    html = (
        '<a href="/screener?t=NVDA,AMD,AVGO,AMD,INTC">Peers</a>'
        '<a href="/screener/stocks?v=111&f=sec_technology">Technology</a>'
    )

    assert parse_finviz_peer_symbols("NVDA", html) == ["AMD", "AVGO", "INTC"]


def test_peer_provider_caches_finviz_symbols(monkeypatch) -> None:
    cache = MemoryCache()
    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def read(self, _limit: int) -> bytes:
            return b'<a href="/screener?t=NVDA,AMD,AVGO">Peers</a>'

    def fake_urlopen(request, timeout: int):
        calls.append((request.full_url, timeout))
        return Response()

    monkeypatch.setattr("backend.app.finviz.urlopen", fake_urlopen)
    provider = FinvizProvider(
        cache,
        peer_ttl_seconds=3600,
    )

    assert provider.get_peers("nvda") == ["AMD", "AVGO"]
    assert provider.get_peers("NVDA") == ["AMD", "AVGO"]
    assert len(calls) == 1
    assert calls[0][0] == "https://finviz.com/stock?t=NVDA"


