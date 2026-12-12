import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from 'react'
import {
  CandlestickSeries,
  ColorType,
  createChart,
  HistogramSeries,
  LineSeries,
  LineStyle,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type MouseEventParams,
  type Time,
} from 'lightweight-charts'
import './App.css'
import type {
  AnalysisSection,
  ProspectReport,
  StockReport,
  SymbolMatch,
} from './types'

const API_URL = import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:8000'
const STATIC_PREVIEW = import.meta.env.VITE_STATIC_PREVIEW === 'true'
const LOCAL_WATCHLIST = 'swing-matrix-watchlist'

type Page = 'hot' | 'watchlists' | 'analyze' | 'screener' | 'prospect'

function readPageRoute(): { page: Page; symbol: string } {
  const [pagePart = '', query = ''] = window.location.hash.slice(1).split('?', 2)
  const page: Page = ['hot', 'watchlists', 'analyze', 'screener', 'prospect'].includes(pagePart)
    ? pagePart as Page
    : 'hot'
  const symbol = page === 'analyze' || page === 'prospect'
    ? new URLSearchParams(query).get('symbol')?.trim().toUpperCase() ?? ''
    : ''
  return { page, symbol }
}

interface RulesResponse {
  criteria: {
    price_below_usd: number
    average_volume_3m_min: number
    short_percent_float_watch: number
    float_shares_watch: number
    float_shares_high_risk: number
    year_range_ratio_watch: number
    max_filter_options: { float_shares: number[] }
  }
  watchlist: string[]
  reference_watchlist: string[]
}

interface ScreenerResponse {
  scanned: number
  matches: StockReport[]
  errors: { symbol: string; message: string }[]
}

interface SymbolSearchResponse {
  matches: SymbolMatch[]
  source: 'yahoo' | 'local'
  warning: string | null
}

interface HotResponse {
  as_of: string | null
  stocks: StockReport[]
  errors: { symbol: string; message: string }[]
  market_scan?: {
    universe: string
    universe_size: number
    scanned_count: number
    unavailable_count: number
    minimum_daily_move_percent: number
    minimum_relative_volume: number
  }
}

const EMPTY_HOT_RESPONSE: HotResponse = { as_of: null, stocks: [], errors: [] }

interface ResearchPoint {
  point: string
  evidence: string
}

interface TradePlanItem {
  check: string
  status: 'met' | 'not_met' | 'unknown'
  evidence: string
}

interface AIAnalysis {
  symbol: string
  swot: {
    strengths: ResearchPoint[]
    weaknesses: ResearchPoint[]
    opportunities: ResearchPoint[]
    threats: ResearchPoint[]
  }
  trade_plan: TradePlanItem[]
  model_used: string
  generated_at: string
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  if (STATIC_PREVIEW) {
    throw new Error('The backend API URL has not been configured for this Pages preview.')
  }
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...init?.headers },
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as
      | { detail?: string }
      | null
    throw new Error(body?.detail ?? `Server error (${response.status})`)
  }
  return (await response.json()) as T
}

function sharePendingRequest<T>(
  requests: Map<string, Promise<T>>,
  key: string,
  create: () => Promise<T>,
): Promise<T> {
  const existing = requests.get(key)
  if (existing) return existing

  const pending = create()
  requests.set(key, pending)
  void pending.then(
    () => {
      if (requests.get(key) === pending) requests.delete(key)
    },
    () => {
      if (requests.get(key) === pending) requests.delete(key)
    },
  )
  return pending
}

const pendingAIRequests = new Map<string, Promise<AIAnalysis>>()

function requestAIAnalysis(symbol: string): Promise<AIAnalysis> {
  return sharePendingRequest(pendingAIRequests, symbol, () =>
    request<AIAnalysis>(`/api/stocks/${encodeURIComponent(symbol)}/ai-analysis`, {
      method: 'POST',
    }),
  )
}

function readWatchlist(fallback: string[]): string[] {
  try {
    const saved = localStorage.getItem(LOCAL_WATCHLIST)
    if (!saved) return fallback
    const parsed: unknown = JSON.parse(saved)
    return Array.isArray(parsed)
      ? parsed.filter((item): item is string => typeof item === 'string')
      : fallback
  } catch {
    return fallback
  }
}

function money(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return 'N/A'
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: digits,
  }).format(value)
}

function compact(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return 'N/A'
  return new Intl.NumberFormat('en-US', {
    notation: 'compact',
    maximumFractionDigits: 2,
  }).format(value)
}

function percent(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return 'N/A'
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
}

function App() {
  const [route, setRoute] = useState(readPageRoute)
  const { page, symbol: selectedSymbol } = route
  const [rules, setRules] = useState<RulesResponse | null>(null)
  const [watchlist, setWatchlist] = useState<string[]>([])
  const [apiError, setApiError] = useState(
    STATIC_PREVIEW
      ? 'GitHub Pages hosts the frontend only. Stock data, AI Analysis, and screening require a running backend.'
      : '',
  )
  const navigateTo = useCallback((nextPage: Page, symbol = '') => {
    const nextRoute = {
      page: nextPage,
      symbol: nextPage === 'analyze' || nextPage === 'prospect'
        ? symbol.trim().toUpperCase()
        : '',
    }
    setRoute(nextRoute)
    const hash = nextRoute.symbol
      ? `#${nextPage}?symbol=${encodeURIComponent(nextRoute.symbol)}`
      : `#${nextPage}`
    if (window.location.hash !== hash) window.history.pushState(null, '', hash)
  }, [])

  const loadRules = useCallback(() => {
    if (STATIC_PREVIEW) return
    request<RulesResponse>('/api/rules')
      .then((response) => {
        setRules(response)
        setWatchlist(readWatchlist(response.watchlist))
        setApiError('')
      })
      .catch((error: Error) => setApiError(error.message))
  }, [])

  useEffect(() => {
    loadRules()
  }, [loadRules])

  useEffect(() => {
    const syncRoute = () => setRoute(readPageRoute())
    window.addEventListener('hashchange', syncRoute)
    window.addEventListener('popstate', syncRoute)
    if (!window.location.hash) {
      window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}#hot`)
    }
    return () => {
      window.removeEventListener('hashchange', syncRoute)
      window.removeEventListener('popstate', syncRoute)
    }
  }, [])

  useEffect(() => {
    if (rules) localStorage.setItem(LOCAL_WATCHLIST, JSON.stringify(watchlist))
  }, [rules, watchlist])

  const addToWatchlist = useCallback((symbol: string) => {
    const normalized = symbol.trim().toUpperCase()
    if (normalized) {
      setWatchlist((current) =>
        current.includes(normalized) ? current : [...current, normalized],
      )
    }
  }, [])

  const removeFromWatchlist = useCallback((symbol: string) => {
    setWatchlist((current) => current.filter((item) => item !== symbol))
  }, [])

  return (
    <div className="app-shell" dir="ltr">
      <header className="topbar">
        <button className="brand" onClick={() => navigateTo('hot')} aria-label="Go to home">
          <span className="brand-orb" aria-hidden="true">✦</span>
          <span className="brand-name">Proofit</span>
          <span className="brand-orb brand-orb-small" aria-hidden="true">✧</span>
        </button>
        <nav className="main-nav" aria-label="Main navigation">
          <button className={page === 'hot' ? 'active' : ''} onClick={() => navigateTo('hot')}>
            Hot stocks
          </button>
          <button
            className={page === 'watchlists' ? 'active' : ''}
            onClick={() => navigateTo('watchlists')}
          >
            Watchlists
          </button>
          <button
            className={page === 'analyze' ? 'active' : ''}
            onClick={() => navigateTo('analyze', selectedSymbol)}
          >
            Analyze
          </button>
          <button
            className={page === 'screener' ? 'active' : ''}
            onClick={() => navigateTo('screener')}
          >
            Screener
          </button>
          <button
            className={page === 'prospect' ? 'active' : ''}
            onClick={() => navigateTo('prospect', selectedSymbol)}
          >
            Prospect
          </button>
        </nav>
        <div className="market-status">
          <span className="status-dot" />
          <span>Closed-market analysis</span>
        </div>
      </header>

      <main className="main-content">
        <div className="page-heading">
          <div className="eyebrow"><span className="eyebrow-line" /> PERSONAL STOCK RESEARCH</div>
          <h1>Proofit</h1>
          <p>Research, track, and screen stocks using swing-trading criteria</p>
        </div>

        {apiError && (
          <div className={STATIC_PREVIEW ? 'inline-warning' : 'error-banner'}>
            {STATIC_PREVIEW ? apiError : (
              <>
                {apiError}. Make sure the API is running at 127.0.0.1:8000.
                <button className="text-action" onClick={loadRules}>Retry connection</button>
              </>
            )}
          </div>
        )}

        {page === 'hot' && (
          <HotPage
            watchlist={watchlist}
            onAdd={addToWatchlist}
            onAnalyze={(symbol) => {
              navigateTo('analyze', symbol)
            }}
          />
        )}
        {page === 'watchlists' && (
          <WatchlistsPage
            watchlist={watchlist}
            referenceWatchlist={rules?.reference_watchlist ?? []}
            shortInterestThreshold={rules?.criteria.short_percent_float_watch ?? 10}
            maxFloat={rules?.criteria.float_shares_watch ?? 50_000_000}
            onAdd={addToWatchlist}
            onRemove={removeFromWatchlist}
            onAnalyze={(symbol) => {
              navigateTo('analyze', symbol)
            }}
          />
        )}
        {page === 'analyze' && (
          <AnalyzePage
            initialSymbol={selectedSymbol}
            watchlist={watchlist}
            criteria={rules?.criteria ?? null}
            onAdd={addToWatchlist}
            onSelectSymbol={(symbol) => navigateTo('analyze', symbol)}
          />
        )}
        {page === 'screener' && (
          <ScreenerPage
            rules={rules}
            watchlist={watchlist}
            onAnalyze={(symbol) => {
              navigateTo('analyze', symbol)
            }}
          />
        )}
        {page === 'prospect' && (
          <ProspectPage
            initialSymbol={selectedSymbol}
            onSelectSymbol={(symbol) => navigateTo('prospect', symbol)}
          />
        )}

        <footer className="footer">
          <span>Proofit · Personal research</span>
          <span>Yahoo Finance data · Completed candles only</span>
        </footer>
      </main>
    </div>
  )
}

function HotPage({
  watchlist,
  onAdd,
  onAnalyze,
}: {
  watchlist: string[]
  onAdd: (symbol: string) => void
  onAnalyze: (symbol: string) => void
}) {
  const [data, setData] = useState<HotResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const refresh = useCallback(() => {
    setLoading(true)
    setError('')
    request<HotResponse>('/api/hot')
      .then(setData)
      .catch((requestError: Error) => setError(requestError.message))
      .finally(() => setLoading(false))
  }, [])

  useEffect(refresh, [refresh])
  const gainers = [...(data?.stocks ?? [])]
    .filter((stock) => (stock.change_percent ?? 0) > 0)
    .sort((left, right) => (right.change_percent ?? 0) - (left.change_percent ?? 0))
  const losers = [...(data?.stocks ?? [])]
    .filter((stock) => (stock.change_percent ?? 0) < 0)
    .sort((left, right) => (left.change_percent ?? 0) - (right.change_percent ?? 0))
  const marketScan = data?.market_scan

  return (
    <section className="view-section">
      <div className="section-title-row">
        <div>
          <div className="section-kicker">S&P 500 DAILY MOVERS</div>
          <h2>Hot stocks</h2>
        </div>
        <button className="button button-outline" onClick={refresh} disabled={loading}>
          <span className={loading ? 'refresh-icon spinning' : 'refresh-icon'}>↻</span>
          {loading ? 'Refreshing…' : 'Refresh data'}
        </button>
      </div>

      <div className="watchlist-summary">
        <div><span className="summary-label">Top gainers</span><strong>{gainers.length}</strong></div>
        <div><span className="summary-label">Top losers</span><strong>{losers.length}</strong></div>
        <div>
          <span className="summary-label">Index stocks scanned</span>
          <strong>
            {data?.market_scan
              ? `${data.market_scan.scanned_count}/${data.market_scan.universe_size}`
              : '—'}
          </strong>
        </div>
        <div>
          <span className="summary-label">Scan filters</span>
          <strong>
            {data?.market_scan
              ? `±${data.market_scan.minimum_daily_move_percent}% / >${data.market_scan.minimum_relative_volume}×`
              : '—'}
          </strong>
        </div>
        <div><span className="summary-label">Data date</span><strong>{data?.as_of ?? '—'}</strong></div>
      </div>

      {error && <div className="error-banner">{error}</div>}
      {marketScan && marketScan.unavailable_count > 0 && (
        <div className="inline-warning">
          Daily history was unavailable for {marketScan.unavailable_count} of {marketScan.universe_size} S&P 500 constituents.
        </div>
      )}
      {data?.errors.map((item) => (
        <div className="inline-warning" key={item.symbol}>{item.symbol}: {item.message}</div>
      ))}
      {loading && !data && <LoadingState />}
      {!loading && !error && data?.stocks.length === 0 && (
        <EmptyState title="No stocks met the scan criteria" message="Try again after the next completed market session." />
      )}
      {(gainers.length > 0 || losers.length > 0) && (
        <div className="hot-movers-grid">
          <HotMoverList
            title="Positive"
            stocks={gainers}
            watchlist={watchlist}
            onAdd={onAdd}
            onAnalyze={onAnalyze}
          />
          <HotMoverList
            title="Negative"
            stocks={losers}
            watchlist={watchlist}
            onAdd={onAdd}
            onAnalyze={onAnalyze}
          />
        </div>
      )}
    </section>
  )
}

function HotMoverList({
  title,
  stocks,
  watchlist,
  onAdd,
  onAnalyze,
}: {
  title: string
  stocks: StockReport[]
  watchlist: string[]
  onAdd: (symbol: string) => void
  onAnalyze: (symbol: string) => void
}) {
  return (
    <section className="hot-movers-column">
      <h3 className={title === 'Positive' ? 'positive' : 'negative'}>{title}</h3>
      {stocks.length === 0 ? (
        <p className="hot-movers-empty">No stocks matched.</p>
      ) : (
        <ol className="hot-mover-list">
          {stocks.map((stock) => {
            const isWatching = watchlist.includes(stock.symbol)
            return (
              <li className="hot-mover-row" key={stock.symbol}>
                <div className="hot-mover-company">
                  <button className="symbol-button" onClick={() => onAnalyze(stock.symbol)}>
                    {stock.symbol}
                  </button>
                  <span>{stock.name}</span>
                </div>
                <div className="hot-mover-values">
                  <strong>{money(stock.price)}</strong>
                  <strong className={(stock.change_percent ?? 0) >= 0 ? 'positive' : 'negative'}>
                    {percent(stock.change_percent)}
                  </strong>
                  <span>{stock.relative_volume == null ? 'N/A' : `${stock.relative_volume}× vol`}</span>
                </div>
                <div className="hot-mover-actions">
                  <button className="text-action" onClick={() => onAnalyze(stock.symbol)}>Analyze</button>
                  <button
                    className={`button ${isWatching ? 'button-success' : 'button-outline'}`}
                    onClick={() => onAdd(stock.symbol)}
                    disabled={isWatching}
                  >
                    {isWatching ? 'Watching' : '+ Watch'}
                  </button>
                </div>
              </li>
            )
          })}
        </ol>
      )}
    </section>
  )
}

type WatchlistView = 'mine' | 'industry' | 'short' | 'low-float'

function WatchlistsPage({
  watchlist,
  referenceWatchlist,
  shortInterestThreshold,
  maxFloat,
  onAdd,
  onRemove,
  onAnalyze,
}: {
  watchlist: string[]
  referenceWatchlist: string[]
  shortInterestThreshold: number
  maxFloat: number
  onAdd: (symbol: string) => void
  onRemove: (symbol: string) => void
  onAnalyze: (symbol: string) => void
}) {
  const [view, setView] = useState<WatchlistView>('mine')
  const [industry, setIndustry] = useState('')
  const [refreshVersion, setRefreshVersion] = useState(0)
  const [result, setResult] = useState<{
    key: string
    data?: HotResponse
    error?: string
  } | null>(null)
  const sourceSymbols = view === 'mine' ? watchlist : referenceWatchlist
  const sourceSymbolsKey = sourceSymbols.join(',')
  const requestKey = `${sourceSymbolsKey}:${refreshVersion}`
  const data = sourceSymbols.length === 0
    ? EMPTY_HOT_RESPONSE
    : result?.key === requestKey
      ? result.data ?? null
      : null
  const error = result?.key === requestKey ? result.error ?? '' : ''
  const loading = sourceSymbols.length > 0 && result?.key !== requestKey

  function refresh() {
    setRefreshVersion((version) => version + 1)
  }

  useEffect(() => {
    if (!sourceSymbolsKey) return
    request<HotResponse>(`/api/hot?symbols=${encodeURIComponent(sourceSymbolsKey)}`)
      .then((response) => setResult({ key: requestKey, data: response }))
      .catch((requestError: Error) => setResult({ key: requestKey, error: requestError.message }))
  }, [requestKey, sourceSymbolsKey])

  function selectView(nextView: WatchlistView) {
    setView(nextView)
    setIndustry('')
  }

  const industries = useMemo(
    () => [...new Set((data?.stocks ?? []).map((stock) => stock.industry ?? stock.sector).filter((name): name is string => Boolean(name)))].sort(),
    [data],
  )
  const visibleStocks = useMemo(() => {
    let stocks = data?.stocks ?? []
    if (view === 'short') {
      stocks = stocks.filter(
        (stock) =>
          stock.short_percent_float != null &&
          stock.short_percent_float > shortInterestThreshold,
      )
    } else if (view === 'low-float') {
      stocks = stocks.filter(
        (stock) => stock.float_shares != null && stock.float_shares < maxFloat,
      )
    }
    if (industry) {
      stocks = stocks.filter((stock) => (stock.industry ?? stock.sector) === industry)
    }
    if (view === 'short') {
      return [...stocks].sort(
        (a, b) => (b.short_percent_float ?? -1) - (a.short_percent_float ?? -1),
      )
    }
    if (view === 'low-float') {
      return [...stocks].sort((a, b) => (a.float_shares ?? Infinity) - (b.float_shares ?? Infinity))
    }
    return stocks
  }, [data, industry, maxFloat, shortInterestThreshold, view])

  const viewDescription: Record<WatchlistView, string> = {
    mine: 'Your saved symbols. Add stocks from Analyze or remove them here.',
    industry: 'Reference stocks grouped by live sector data; filter to inspect individual industries.',
    short: `Reference stocks with verified short interest above ${shortInterestThreshold}% of float. Missing data is excluded.`,
    'low-float': `Reference stocks with verified float below ${compact(maxFloat)} shares. Missing data is excluded.`,
  }

  return (
    <section className="view-section">
      <div className="section-title-row">
        <div>
          <div className="section-kicker">WATCHLISTS / MARKET VIEWS</div>
          <h2>Watchlists</h2>
          <p className="section-description">{viewDescription[view]}</p>
        </div>
        <button className="button button-outline" onClick={refresh} disabled={loading}>
          <span className={loading ? 'refresh-icon spinning' : 'refresh-icon'}>↻</span>
          {loading ? 'Refreshing…' : 'Refresh list'}
        </button>
      </div>

      {view === 'mine' && <WatchlistAdd watchlist={watchlist} onAdd={onAdd} />}

      <div className="watchlist-tabs" role="group" aria-label="Watchlist categories">
        <button className={view === 'mine' ? 'selected' : ''} onClick={() => selectView('mine')}>
          My watchlist
        </button>
        <button className={view === 'industry' ? 'selected' : ''} onClick={() => selectView('industry')}>
          Industry mix
        </button>
        <button className={view === 'short' ? 'selected' : ''} onClick={() => selectView('short')}>
          High short float
        </button>
        <button className={view === 'low-float' ? 'selected' : ''} onClick={() => selectView('low-float')}>
          Low float
        </button>
      </div>

      {(view === 'industry' || view === 'short' || view === 'low-float') && industries.length > 0 && (
        <div className="industry-filters" aria-label="Filter by industry">
          <button className={!industry ? 'selected' : ''} onClick={() => setIndustry('')}>All industries</button>
          {industries.map((sector) => (
            <button className={industry === sector ? 'selected' : ''} key={sector} onClick={() => setIndustry(sector)}>
              {sector}
            </button>
          ))}
        </div>
      )}

      <div className="watchlist-summary">
        <div><span className="summary-label">Showing</span><strong>{visibleStocks.length}</strong></div>
        <div><span className="summary-label">Symbols scanned</span><strong>{sourceSymbols.length}</strong></div>
        <div><span className="summary-label">Last completed close</span><strong>{data?.as_of ?? '—'}</strong></div>
      </div>

      {error && <div className="error-banner">{error}</div>}
      {data?.errors.map((item) => (
        <div className="inline-warning" key={item.symbol}>{item.symbol}: {item.message}</div>
      ))}
      {loading && !data && <LoadingState />}
      {!loading && data && visibleStocks.length === 0 && (
        <EmptyState
          title={view === 'mine' ? 'Your watchlist is empty' : 'No verified matches in this list'}
          message={
            view === 'mine'
              ? 'Analyze a symbol and add it to your watchlist.'
              : 'No stocks meet this filter with the currently available data. Missing values are not guessed.'
          }
        />
      )}
      {visibleStocks.length > 0 && (
        <StockCardGrid
          stocks={visibleStocks}
          isWatching={(symbol) => watchlist.includes(symbol)}
          onAdd={onAdd}
          onRemove={onRemove}
          onAnalyze={onAnalyze}
          canRemove={view === 'mine'}
        />
      )}
    </section>
  )
}

function StockCardGrid({
  stocks,
  isWatching,
  onAdd,
  onRemove,
  onAnalyze,
  canRemove = false,
}: {
  stocks: StockReport[]
  isWatching: (symbol: string) => boolean
  onAdd: (symbol: string) => void
  onRemove?: (symbol: string) => void
  onAnalyze: (symbol: string) => void
  canRemove?: boolean
}) {
  return (
    <div className="stock-grid">
      {stocks.map((stock, index) => (
        <article className="stock-card" key={stock.symbol}>
          <div className="stock-card-top">
            <div className="rank-number">{String(index + 1).padStart(2, '0')}</div>
            <div className="stock-identity">
              <button className="symbol-button" onClick={() => onAnalyze(stock.symbol)}>{stock.symbol}</button>
              <span>{stock.name}</span>
            </div>
            {canRemove && onRemove ? (
              <button className="remove-watch" onClick={() => onRemove(stock.symbol)} title="Remove from watchlist">×</button>
            ) : null}
          </div>
          <MiniChart history={stock.history} positive={(stock.change_percent ?? 0) >= 0} />
          <div className="stock-price-row">
            <strong>{money(stock.price)}</strong>
            <span className={(stock.change_percent ?? 0) >= 0 ? 'positive' : 'negative'}>
              {percent(stock.change_percent)}
            </span>
          </div>
          <div className="stock-card-metrics">
            <div><span>Relative volume</span><strong>{stock.relative_volume == null ? 'N/A' : `${stock.relative_volume}×`}</strong></div>
            <div><span>Short % float</span><strong>{stock.short_percent_float == null ? 'N/A' : `${stock.short_percent_float.toFixed(1)}%`}</strong></div>
            <div><span>Industry</span><strong>{stock.industry ?? stock.sector ?? 'N/A'}</strong></div>
          </div>
          <div className="stock-card-actions">
            <button className="text-action" onClick={() => onAnalyze(stock.symbol)}>View analysis <span>→</span></button>
            {!canRemove && (
              <button className={`button ${isWatching(stock.symbol) ? 'button-success' : 'button-outline'}`} onClick={() => onAdd(stock.symbol)} disabled={isWatching(stock.symbol)}>
                {isWatching(stock.symbol) ? 'In your list' : '+ Watch'}
              </button>
            )}
          </div>
        </article>
      ))}
    </div>
  )
}

function SymbolSearchInput({
  id,
  label,
  placeholder,
  buttonLabel,
  panelClassName = '',
  emptyHint,
  onSelect,
}: {
  id: string
  label: string
  placeholder: string
  buttonLabel: string
  panelClassName?: string
  emptyHint: string
  onSelect: (match: SymbolMatch) => string | void
}) {
  const [query, setQuery] = useState('')
  const [suggestions, setSuggestions] = useState<SymbolMatch[]>([])
  const [notice, setNotice] = useState('')
  const [searching, setSearching] = useState(false)
  const [activeSuggestion, setActiveSuggestion] = useState(0)

  useEffect(() => {
    const value = query.trim().toUpperCase()
    if (!value) return

    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      request<SymbolSearchResponse>(`/api/symbols?q=${encodeURIComponent(value)}`, {
        signal: controller.signal,
      })
        .then((response) => {
          setSuggestions(
            response.matches.filter((match) => match.symbol.startsWith(value)),
          )
          setNotice(response.warning ?? '')
          setActiveSuggestion(0)
          setSearching(false)
        })
        .catch((requestError: Error) => {
          if (requestError.name !== 'AbortError') {
            setSuggestions([])
            setNotice(requestError.message)
            setSearching(false)
          }
        })
    }, 250)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [query])

  function selectSymbol(match: SymbolMatch) {
    const message = onSelect(match)
    setQuery('')
    setSuggestions([])
    setSearching(false)
    setNotice(message ?? '')
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const match = suggestions[activeSuggestion]
    if (match) selectSymbol(match)
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActiveSuggestion((value) => Math.min(value + 1, suggestions.length - 1))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveSuggestion((value) => Math.max(value - 1, 0))
    } else if (event.key === 'Enter' && suggestions.length > 0) {
      event.preventDefault()
      selectSymbol(suggestions[activeSuggestion])
    } else if (event.key === 'Escape') {
      setSuggestions([])
    }
  }

  return (
    <div className={`search-panel ${panelClassName}`.trim()}>
      <form className="search-field-wrap" onSubmit={handleSubmit}>
        <label htmlFor={id}>{label}</label>
        <div className="search-field">
          <span className="search-icon" aria-hidden="true">⌕</span>
          <input
            id={id}
            value={query}
            onChange={(event) => {
              const value = event.target.value.toUpperCase()
              setQuery(value)
              setSuggestions([])
              setNotice('')
              setSearching(Boolean(value.trim()))
            }}
            onKeyDown={handleKeyDown}
            placeholder={placeholder}
            autoComplete="off"
            aria-autocomplete="list"
            aria-expanded={suggestions.length > 0}
          />
          <button
            className="button button-primary"
            type="submit"
            disabled={searching || suggestions.length === 0}
          >
            {buttonLabel}
          </button>
        </div>
        {suggestions.length > 0 && (
          <ul className="suggestion-list" role="listbox">
            {suggestions.map((match, index) => (
              <li key={match.symbol}>
                <button
                  className={activeSuggestion === index ? 'suggestion-active' : ''}
                  type="button"
                  role="option"
                  aria-selected={activeSuggestion === index}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => selectSymbol(match)}
                >
                  <strong>{match.symbol}</strong>
                  <span>{match.name}</span>
                  <small>{match.exchange}</small>
                </button>
              </li>
            ))}
          </ul>
        )}
        <span className={notice ? 'field-hint search-notice' : 'field-hint'} aria-live="polite">
          {notice || (searching
            ? 'Searching symbols…'
            : query && suggestions.length === 0
              ? 'No matching stocks found.'
              : emptyHint)}
        </span>
      </form>
    </div>
  )
}

function WatchlistAdd({
  watchlist,
  onAdd,
}: {
  watchlist: string[]
  onAdd: (symbol: string) => void
}) {
  return (
    <SymbolSearchInput
      id="watchlist-symbol-search"
      label="Add a stock to your watchlist"
      placeholder="Type a ticker, e.g. AAPL"
      buttonLabel="Add selected stock"
      emptyHint="Search symbols, then select a result to add it."
      panelClassName="watchlist-add-panel"
      onSelect={(match) => {
        if (watchlist.includes(match.symbol)) {
          return `${match.symbol} is already in your watchlist.`
        }
        onAdd(match.symbol)
        return `${match.symbol} added to your watchlist.`
      }}
    />
  )
}

function AnalyzePage({
  initialSymbol,
  watchlist,
  criteria,
  onAdd,
  onSelectSymbol,
}: {
  initialSymbol: string
  watchlist: string[]
  criteria: RulesResponse['criteria'] | null
  onAdd: (symbol: string) => void
  onSelectSymbol: (symbol: string) => void
}) {
  const [report, setReport] = useState<StockReport | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!initialSymbol) {
      setReport(null)
      return
    }
    const controller = new AbortController()
    setLoading(true)
    setError('')
    request<StockReport>(`/api/stocks/${encodeURIComponent(initialSymbol)}`, {
      signal: controller.signal,
    })
      .then(setReport)
      .catch((requestError: Error) => {
        if (requestError.name !== 'AbortError') setError(requestError.message)
      })
      .finally(() => setLoading(false))
    return () => controller.abort()
  }, [initialSymbol])

  return (
    <section className="view-section analyze-page">
      <div className="section-title-row">
        <div>
          <div className="section-kicker">STOCK ANALYSIS</div>
          <h2>Analyze a stock</h2>
          <p className="section-description">Company metrics, charts, and AI Analysis.</p>
        </div>
      </div>

      <AnalyzeSymbolSearch onSelect={onSelectSymbol} />

      {error && <div className="error-banner">{error}</div>}
      {loading && <LoadingState />}
      {!report && !loading && !error && (
        <EmptyState
          title="Select a stock to analyze"
          message="Search for a ticker above, or choose a stock from Hot Stocks, Watchlists, or the Screener."
        />
      )}
      {report && (
        <StockAnalysis
          key={report.symbol}
          report={report}
          criteria={criteria}
          isWatching={watchlist.includes(report.symbol)}
          onAdd={() => onAdd(report.symbol)}
        />
      )}
    </section>
  )
}

function AnalyzeSymbolSearch({ onSelect }: { onSelect: (symbol: string) => void }) {
  return (
    <SymbolSearchInput
      id="analyze-symbol-search"
      label="Search for a stock to analyze"
      placeholder="Type a ticker, e.g. AAPL"
      buttonLabel="Analyze selected stock"
      emptyHint="Search by ticker and choose a result to open its analysis."
      panelClassName="analyze-search-panel"
      onSelect={(match) => onSelect(match.symbol)}
    />
  )
}

function StockAnalysis({
  report,
  criteria,
  isWatching,
  onAdd,
}: {
  report: StockReport
  criteria: RulesResponse['criteria'] | null
  isWatching: boolean
  onAdd: () => void
}) {
  const [aiAnalysis, setAIAnalysis] = useState<AIAnalysis | null>(null)
  const [aiLoading, setAILoading] = useState(true)
  const [aiError, setAIError] = useState('')
  const metrics = [
    { label: 'Closing price', value: money(report.price), change: percent(report.change_percent) },
    { label: 'Average volume', value: compact(report.average_volume_3m), change: '3 months' },
    { label: 'Short % of float', value: report.short_percent_float == null ? 'N/A' : `${report.short_percent_float.toFixed(2)}%`, change: 'Latest snapshot' },
    { label: '52-week range', value: report.year_range_ratio == null ? 'N/A' : `${report.year_range_ratio.toFixed(2)}×`, change: 'High / low' },
    { label: 'Forward P/E', value: report.forward_pe == null ? 'N/A' : `${report.forward_pe.toFixed(2)}×`, change: 'Yahoo Finance' },
    { label: 'Trailing P/E', value: report.trailing_pe == null ? 'N/A' : `${report.trailing_pe.toFixed(2)}×`, change: 'Yahoo Finance' },
    { label: 'Average analyst target', value: money(report.target_mean_price), change: 'Yahoo Finance' },
  ]

  useEffect(() => {
    let active = true
    requestAIAnalysis(report.symbol)
      .then((analysis) => {
        if (active) setAIAnalysis(analysis)
      })
      .catch(() => {
        if (active) setAIError('AI analysis is unavailable right now. Please try again later.')
      })
      .finally(() => {
        if (active) setAILoading(false)
      })
    return () => {
      active = false
    }
  }, [report.symbol])

  const swotCategories = [
    { key: 'strengths' as const, label: 'Strengths' },
    { key: 'weaknesses' as const, label: 'Weaknesses' },
    { key: 'opportunities' as const, label: 'Opportunities' },
    { key: 'threats' as const, label: 'Threats' },
  ]

  return (
    <div className="analysis-layout">
      <div className="analysis-main">
        <div className="report-heading">
          <div className="report-company">
            <span className="ticker-monogram">{report.symbol.slice(0, 1)}</span>
            <div>
              <div className="company-name">{report.name}</div>
              <div className="company-meta"><b>{report.symbol}</b><span>·</span>{report.exchange ?? 'Exchange N/A'}<span>·</span>{report.sector ?? 'Sector N/A'}</div>
            </div>
          </div>
          <button className={`button ${isWatching ? 'button-success' : 'button-outline'}`} onClick={onAdd} disabled={isWatching}>
            {isWatching ? '✓ In watchlist' : '+ Add to watchlist'}
          </button>
        </div>

        {report.warnings.map((warning) => <div className="inline-warning" key={warning}>{warning}</div>)}

        <div className="metric-strip">
          {metrics.map((metric, index) => (
            <div className="top-metric" key={metric.label}>
              <span className="top-metric-label">{metric.label}</span>
              <strong className={index === 0 && (report.change_percent ?? 0) < 0 ? 'negative' : ''}>{metric.value}</strong>
              <small>{metric.change}</small>
            </div>
          ))}
        </div>

        <section className="main-points-panel">
          <div className="main-points-heading">
            <div className="section-kicker">KEY STOCK POINTS</div>
            <h3>Main points to consider</h3>
          </div>
          <div className="main-points-grid">
            <div><span>Trend</span><strong className={report.trend === 'Rising' ? 'positive' : report.trend === 'Falling' ? 'negative' : ''}>{report.trend ?? 'N/A'}</strong></div>
            <div><span>Market cap</span><strong>{report.market_cap_class ?? 'N/A'}</strong></div>
            <div><span>Price below ${criteria?.price_below_usd ?? 'N/A'}</span><strong>{report.price == null || !criteria ? 'N/A' : report.price < criteria.price_below_usd ? 'Yes' : 'No'}</strong></div>
            <div><span>Average volume ≥ {criteria ? compact(criteria.average_volume_3m_min) : 'N/A'}</span><strong>{report.average_volume_3m == null || !criteria ? 'N/A' : report.average_volume_3m >= criteria.average_volume_3m_min ? 'Yes' : 'No'}</strong></div>
          </div>
          <p className="aside-footnote">Criteria summary only — not a score or trade signal.</p>
        </section>

        <section className="chart-panel">
          <div className="panel-heading">
            <div>
              <div className="section-kicker">COMPLETED CANDLES · PRICE INDICATORS</div>
              <h3>Price charts</h3>
            </div>
          </div>
          <div className="chart-indicator-key" aria-label="Chart indicator legend">
            {report.indicator_settings.moving_average_periods.map((period, index) => (
              <span key={period}><i className={index === 0 ? 'indicator-sma50' : 'indicator-sma200'} />SMA {period}</span>
            ))}
            <span><i className="indicator-manual-line" />Manual line</span>
            <span><i className="indicator-volume-average" />Volume average</span>
            <span><i className="indicator-fibonacci" />Manual Fibonacci</span>
          </div>
          <div className="dual-chart-grid">
            <section className="chart-card">
              <h4>Daily</h4>
              <PriceChart
                candles={report.history}
                timeframe="day"
                indicatorSettings={report.indicator_settings}
              />
            </section>
            <section className="chart-card">
              <h4>Weekly</h4>
              <PriceChart
                candles={report.weekly_history}
                timeframe="week"
                indicatorSettings={report.indicator_settings}
              />
            </section>
          </div>
          <p className="chart-method-note">
            Simple moving averages are used instead of exponential moving averages. Use the Fibonacci tool above either chart to draw retracement levels manually.
          </p>
        </section>

        <section className="analysis-sections">
          <div className="panel-heading section-list-heading">
            <div><div className="section-kicker">STOCK DETAILS</div><h3>Analysis sections</h3></div>
          </div>
          {report.analysis_sections.map((section) => (
            <AnalysisSectionView key={section.id} section={section} />
          ))}
        </section>

        <section className="research-panel" aria-live="polite">
          <div className="panel-heading">
            <div>
              <h3>AI Analysis</h3>
            </div>
            {aiAnalysis && (
              <span className="research-meta">
                Updated {new Date(aiAnalysis.generated_at).toLocaleString()}
              </span>
            )}
          </div>
          <p className="ai-disclosure">
            Informational analysis only—not investment advice or a buy/sell recommendation. Unsupported facts remain unavailable.
          </p>

          <div className="research-ai-grid">
            <section className="research-card">
              <h4>SWOT analysis</h4>
              {aiLoading && <LoadingState />}
              {aiError && <div className="error-banner">{aiError}</div>}
              {aiAnalysis && (
                <div className="swot-grid">
                  {swotCategories.map((category) => {
                      const items = aiAnalysis.swot[category.key]
                    return (
                      <section className="swot-category" key={category.key}>
                        <h5>{category.label}</h5>
                        {items.length > 0 ? (
                          <ul>
                            {items.map((item, index) => (
                              <li key={`${category.key}-${index}`}>
                                <strong>{item.point}</strong>
                                <small>Evidence: {item.evidence}</small>
                              </li>
                            ))}
                          </ul>
                        ) : <p className="research-empty">No verified source evidence available.</p>}
                      </section>
                    )
                  })}
                </div>
              )}
            </section>

            <section className="research-card">
              <h4>Trade plan</h4>
              {aiLoading && <LoadingState />}
              {aiError && <p className="research-empty">The trade plan is unavailable until AI Analysis succeeds.</p>}
              {aiAnalysis && aiAnalysis.trade_plan.length > 0 ? (
                <ul className="trade-plan-list">
                  {aiAnalysis.trade_plan.map((item, index) => (
                    <li key={`trade-check-${index}`}>
                      <span className={`check-status check-${item.status}`}>{item.status.replace('_', ' ')}</span>
                      <strong>{item.check}</strong>
                      <small>Evidence: {item.evidence}</small>
                    </li>
                  ))}
                </ul>
              ) : aiAnalysis ? (
                <p className="research-empty">No plan points could be verified from the available data.</p>
              ) : null}
            </section>
          </div>
          <p className="research-disclaimer">
            This analysis does not provide entries, exits, targets, position sizing, or buy/sell advice.
          </p>
        </section>
      </div>
    </div>
  )
}

const PROSPECT_ESTIMATES_KEY = 'proofit-prospect-estimates'

interface SavedGrowthEstimate {
  percent: number
  date: string
}

type ProspectDisplayRow = {
  label: string
  type: 'heading' | 'number' | 'per_share' | 'percent'
  values: Record<string, number | null>
}

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function readGrowthEstimate(symbol: string): SavedGrowthEstimate | null {
  const raw = localStorage.getItem(PROSPECT_ESTIMATES_KEY)
  if (!raw) return null
  const parsed: unknown = JSON.parse(raw)
  if (!isObjectRecord(parsed)) {
    throw new Error('Saved Prospect estimates are not in a readable format.')
  }
  const value = parsed[symbol]
  if (
    !isObjectRecord(value) ||
    typeof value.percent !== 'number' ||
    !Number.isFinite(value.percent) ||
    typeof value.date !== 'string'
  ) {
    return null
  }
  return { percent: value.percent, date: value.date }
}

function writeGrowthEstimate(symbol: string, estimate: SavedGrowthEstimate | null) {
  const raw = localStorage.getItem(PROSPECT_ESTIMATES_KEY)
  const parsed: unknown = raw ? JSON.parse(raw) : {}
  if (!isObjectRecord(parsed)) {
    throw new Error('Saved Prospect estimates are not in a readable format.')
  }
  const values = { ...parsed }
  if (estimate) values[symbol] = estimate
  else delete values[symbol]
  localStorage.setItem(PROSPECT_ESTIMATES_KEY, JSON.stringify(values))
}

function prospectPrice(value: number | null, currency: string | null): string {
  if (value == null || !Number.isFinite(value)) return 'N/A'
  const currencyCode = currency?.toUpperCase()
  if (currencyCode && /^[A-Z]{3}$/.test(currencyCode)) {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency: currencyCode,
      maximumFractionDigits: 2,
    }).format(value)
  }
  return `${new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 }).format(value)}${currency ? ` ${currency}` : ''}`
}

function prospectNumber(value: number | null, type: ProspectDisplayRow['type'], currency: string | null): string {
  if (value == null || !Number.isFinite(value)) return '—'
  if (type === 'percent') return `${(value * 100).toFixed(2)}%`
  if (type === 'per_share') return prospectPrice(value, currency)
  return new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 }).format(value)
}

function ProspectDataTable({
  years,
  rows,
  currency,
}: {
  years: number[]
  rows: ProspectDisplayRow[]
  currency: string | null
}) {
  return (
    <div className="prospect-table-scroll">
      <table className="prospect-data-table">
        <thead>
          <tr>
            <th>Metric</th>
            {years.map((year) => <th key={year}>{year}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => row.type === 'heading' ? (
            <tr className="prospect-table-heading" key={`${row.label}-${index}`}>
              <th colSpan={years.length + 1}>{row.label}</th>
            </tr>
          ) : (
            <tr key={`${row.label}-${index}`}>
              <th scope="row">{row.label}</th>
              {years.map((year) => (
                <td key={year}>{prospectNumber(row.values[String(year)] ?? null, row.type, currency)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ProspectPage({
  initialSymbol,
  onSelectSymbol,
}: {
  initialSymbol: string
  onSelectSymbol: (symbol: string) => void
}) {
  const [report, setReport] = useState<ProspectReport | null>(null)
  const [growthInput, setGrowthInput] = useState('')
  const [savedEstimate, setSavedEstimate] = useState<SavedGrowthEstimate | null>(null)
  const [activeStatement, setActiveStatement] = useState<'income' | 'balance' | 'cash_flow'>('income')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const fetchProspect = useCallback((
    symbol: string,
    estimate: SavedGrowthEstimate | null,
    signal?: AbortSignal,
  ) => {
    const params = new URLSearchParams()
    if (estimate) {
      params.set('g_analyst', String(estimate.percent / 100))
      params.set('g_analyst_date', estimate.date)
    }
    const queryString = params.toString()
    const query = queryString ? `?${queryString}` : ''
    return request<ProspectReport>(
      `/api/prospect/${encodeURIComponent(symbol)}${query}`,
      { signal },
    )
  }, [])

  useEffect(() => {
    if (!initialSymbol) {
      setReport(null)
      setGrowthInput('')
      setSavedEstimate(null)
      setError('')
      return
    }

    const controller = new AbortController()
    let estimate: SavedGrowthEstimate | null = null
    let storageError = ''
    try {
      estimate = readGrowthEstimate(initialSymbol)
    } catch (readError) {
      storageError = readError instanceof Error
        ? readError.message
        : 'Could not read the saved growth estimate.'
    }
    setSavedEstimate(estimate)
    setGrowthInput(estimate ? String(estimate.percent) : '')
    setReport(null)
    setLoading(true)
    setError(storageError)
    fetchProspect(initialSymbol, estimate, controller.signal)
      .then((result) => {
        setReport(result)
        if (!storageError) setError('')
      })
      .catch((requestError: Error) => {
        if (requestError.name !== 'AbortError') setError(requestError.message)
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [fetchProspect, initialSymbol])

  async function applyGrowthEstimate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!initialSymbol) return
    const rawValue = growthInput.trim()
    const percentValue = rawValue ? Number(rawValue) : null
    if (
      percentValue != null &&
      (!Number.isFinite(percentValue) || percentValue < -100)
    ) {
      setError('Enter an analyst growth estimate of at least -100%.')
      return
    }
    const estimate = percentValue == null
      ? null
      : { percent: percentValue, date: new Date().toISOString().slice(0, 10) }
    let storageError = ''
    try {
      writeGrowthEstimate(initialSymbol, estimate)
    } catch (writeError) {
      storageError = writeError instanceof Error
        ? writeError.message
        : 'Could not save this estimate in the current browser.'
    }
    setSavedEstimate(estimate)
    setLoading(true)
    setError(storageError)
    try {
      setReport(await fetchProspect(initialSymbol, estimate))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Prospect data could not be loaded.')
    } finally {
      setLoading(false)
    }
  }

  const statement = report?.statements[activeStatement]
  const historyYears = report?.history.map((row) => row.year) ?? []
  const historyRows: ProspectDisplayRow[] = report ? [
    { label: 'Book value per share', type: 'per_share', values: Object.fromEntries(report.history.map((row) => [row.year, row.bvps])) },
    { label: "Shareholders' equity", type: 'number', values: Object.fromEntries(report.history.map((row) => [row.year, row.equity])) },
    { label: 'Shares outstanding', type: 'number', values: Object.fromEntries(report.history.map((row) => [row.year, row.shares])) },
    { label: 'Book value growth', type: 'percent', values: Object.fromEntries(report.history.map((row) => [row.year, row.growth.bvps])) },
    { label: 'Diluted EPS', type: 'per_share', values: Object.fromEntries(report.history.map((row) => [row.year, row.eps])) },
    { label: 'EPS growth', type: 'percent', values: Object.fromEntries(report.history.map((row) => [row.year, row.growth.eps])) },
    { label: 'Revenue', type: 'number', values: Object.fromEntries(report.history.map((row) => [row.year, row.revenue])) },
    { label: 'Revenue growth', type: 'percent', values: Object.fromEntries(report.history.map((row) => [row.year, row.growth.revenue])) },
    { label: 'Free cash flow', type: 'number', values: Object.fromEntries(report.history.map((row) => [row.year, row.fcf])) },
    { label: 'Free cash flow growth', type: 'percent', values: Object.fromEntries(report.history.map((row) => [row.year, row.growth.fcf])) },
    { label: 'ROIC', type: 'percent', values: Object.fromEntries(report.history.map((row) => [row.year, row.roic])) },
    { label: 'Average P/E', type: 'number', values: Object.fromEntries(report.history.map((row) => [row.year, row.average_pe])) },
    { label: 'Long-term debt', type: 'number', values: Object.fromEntries(report.history.map((row) => [row.year, row.long_term_debt])) },
    { label: 'Debt repayment years', type: 'number', values: Object.fromEntries(report.history.map((row) => [row.year, row.debt_years_to_repay])) },
  ] : []
  const marginRows: ProspectDisplayRow[] = report ? [
    { label: 'Revenue', type: 'number', values: Object.fromEntries(report.margins.annual.map((row) => [row.year, row.revenue])) },
    { label: 'Gross profit', type: 'number', values: Object.fromEntries(report.margins.annual.map((row) => [row.year, row.gross_profit])) },
    { label: 'Operating profit', type: 'number', values: Object.fromEntries(report.margins.annual.map((row) => [row.year, row.operating_profit])) },
    { label: 'Net income', type: 'number', values: Object.fromEntries(report.margins.annual.map((row) => [row.year, row.net_income])) },
    { label: 'Gross margin', type: 'percent', values: Object.fromEntries(report.margins.annual.map((row) => [row.year, row.gross_margin])) },
    { label: 'Operating margin', type: 'percent', values: Object.fromEntries(report.margins.annual.map((row) => [row.year, row.operating_margin])) },
    { label: 'Profit margin', type: 'percent', values: Object.fromEntries(report.margins.annual.map((row) => [row.year, row.profit_margin])) },
  ] : []
  const growthColumns: { key: 'long' | 'g5' | 'g3' | 'g1'; label: string }[] = [
    { key: 'long', label: report?.basis === '5Y' ? '5Y' : 'Long' },
    { key: 'g5', label: '5Y' },
    { key: 'g3', label: '3Y' },
    { key: 'g1', label: '1Y' },
  ]
  const bigFiveRows: {
    label: string
    values: (number | null)[]
    pass: boolean | null
  }[] = report ? [
    {
      label: 'ROIC',
      values: [
        report.big_five.roic.avg_long,
        report.big_five.roic.avg_5,
        null,
        report.big_five.roic.avg_1,
      ],
      pass: report.big_five.roic.pass ?? null,
    },
    { label: 'Equity / BVPS', values: growthColumns.map(({ key }) => report.big_five.equity[key]), pass: report.big_five.equity.pass ?? null },
    { label: 'EPS', values: growthColumns.map(({ key }) => report.big_five.eps[key]), pass: report.big_five.eps.pass ?? null },
    { label: 'Sales', values: growthColumns.map(({ key }) => report.big_five.sales[key]), pass: report.big_five.sales.pass ?? null },
    { label: 'Free cash flow', values: growthColumns.map(({ key }) => report.big_five.fcf[key]), pass: report.big_five.fcf.pass ?? null },
  ] : []
  const statusLabels: Record<string, string> = {
    below_mos: 'Below MOS',
    between_mos_and_sticker: 'Between MOS and Sticker',
    above_sticker: 'Above Sticker',
    unavailable_currency_mismatch: 'Currency mismatch',
    unavailable_price: 'Price unavailable',
    na: 'Not available',
  }
  const flagLabels: Record<string, string> = {
    no_analyst: 'No analyst estimate',
    no_hist_pe: 'Historical P/E unavailable',
    ltd_missing: 'Debt field unavailable',
    short_window: '5 annual points',
    currency_mismatch: 'Currency mismatch',
    analyst_stale: 'Analyst estimate is over 120 days old',
  }

  return (
    <section className="view-section prospect-page">
      <div className="section-title-row">
        <div>
          <div className="section-kicker">COMPANY VALUATION</div>
          <h2>Prospect</h2>
          <p className="section-description">Historical business quality, margins, valuation, and financial statements.</p>
        </div>
      </div>

      <SymbolSearchInput
        id="prospect-symbol-search"
        label="Search for a stock"
        placeholder="Type a ticker, e.g. AAPL"
        buttonLabel="Load prospect"
        emptyHint="Search by ticker and choose a result."
        panelClassName="prospect-search-panel"
        onSelect={(match) => onSelectSymbol(match.symbol)}
      />

      <p className="prospect-disclaimer">
        Informational valuation aid only—not investment advice or a buy/sell recommendation.
      </p>
      {error && <div className="error-banner">{error}</div>}
      {loading && <LoadingState />}
      {report?.warnings.map((warning) => (
        <div className="inline-warning" key={warning}>{warning}</div>
      ))}
      {!initialSymbol && !loading && (
        <EmptyState
          title="Search for a company"
          message="Choose a ticker above to load its Prospect valuation and statements."
        />
      )}
      {report && (
        <>
          <section className="prospect-panel">
            <div className="prospect-company-heading">
              <div>
                <span className="section-kicker">{report.ticker.identifier}</span>
                <h3>{report.ticker.name}</h3>
              </div>
              <span className={`prospect-status prospect-status-${report.status}`}>
                {statusLabels[report.status] ?? report.status.replaceAll('_', ' ')}
              </span>
            </div>
            <div className="prospect-summary-grid">
              <div><span>Latest price</span><strong>{prospectPrice(report.price, report.price_currency)}</strong></div>
              <div><span>Sticker Price</span><strong>{prospectPrice(report.sticker, report.currency)}</strong></div>
              <div><span>MOS Price</span><strong>{prospectPrice(report.mos_price, report.currency)}</strong></div>
              <div><span>Historical window</span><strong>{report.basis}</strong></div>
              <div><span>Complete annual points</span><strong>{report.points}</strong></div>
            </div>
            {report.flags.length > 0 && (
              <div className="prospect-flags">
                {report.flags.map((flag) => (
                  <span key={flag}>{flagLabels[flag] ?? flag.replaceAll('_', ' ')}</span>
                ))}
              </div>
            )}
            {report.reason && <p className="prospect-note">Sticker Price unavailable: {report.reason.replaceAll('_', ' ')}.</p>}
          </section>

          <section className="prospect-panel">
            <div className="panel-heading">
              <div><div className="section-kicker">VALUATION INPUTS</div><h3>Sticker Price calculation</h3></div>
            </div>
            <form className="prospect-growth-form" onSubmit={applyGrowthEstimate}>
              <label htmlFor="prospect-growth-input">Analyst long-term EPS growth (%)</label>
              <div className="prospect-growth-input-row">
                <input
                  id="prospect-growth-input"
                  type="number"
                  min="-100"
                  step="0.1"
                  value={growthInput}
                  onChange={(event) => setGrowthInput(event.target.value)}
                  placeholder="Optional"
                  disabled={!initialSymbol}
                />
                <button className="button button-primary" type="submit" disabled={loading || !initialSymbol}>
                  {growthInput.trim() ? 'Apply estimate' : 'Clear estimate'}
                </button>
              </div>
              <span className="field-hint">
                Without an estimate, historical BVPS growth is used. Values are saved in this browser only.
                {savedEstimate ? ` Saved ${savedEstimate.percent}% on ${savedEstimate.date}.` : ''}
              </span>
            </form>
            <div className="prospect-input-grid">
              <div><span>Current diluted EPS (TTM)</span><strong>{prospectPrice(report.inputs.eps_ttm, report.currency)}</strong></div>
              <div><span>Historical BVPS growth</span><strong>{percent(report.inputs.g_hist == null ? null : report.inputs.g_hist * 100)}</strong></div>
              <div><span>Growth used</span><strong>{percent(report.inputs.g == null ? null : report.inputs.g * 100)}</strong></div>
              <div><span>Historical P/E cap</span><strong>{report.inputs.historical_pe == null ? 'N/A' : report.inputs.historical_pe.toFixed(2)}</strong></div>
              <div><span>Estimated P/E used</span><strong>{report.inputs.pe == null ? 'N/A' : report.inputs.pe.toFixed(2)}</strong></div>
              <div><span>Minimum return</span><strong>{percent(report.inputs.minimum_return * 100)}</strong></div>
              <div><span>Future EPS</span><strong>{prospectPrice(report.inputs.future_eps, report.currency)}</strong></div>
              <div><span>Future stock price</span><strong>{prospectPrice(report.inputs.future_price, report.currency)}</strong></div>
            </div>
          </section>

          <section className="prospect-panel">
            <div className="panel-heading">
              <div><div className="section-kicker">BUSINESS QUALITY</div><h3>Big Five</h3></div>
              <span className={report.rule1_pass ? 'prospect-result-pass' : 'prospect-result-fail'}>
                {report.rule1_pass ? 'All required criteria pass' : 'One or more criteria do not pass'}
              </span>
            </div>
            <div className="prospect-table-scroll">
              <table className="prospect-score-table">
                <thead>
                  <tr>
                    <th>Metric</th>
                    {growthColumns.map((column, index) => (
                      <th key={`${column.key}-${index}`}>{column.label}</th>
                    ))}
                    <th>Threshold</th>
                    <th>Result</th>
                  </tr>
                </thead>
                <tbody>
                  {bigFiveRows.map((row) => (
                    <tr key={row.label}>
                      <th scope="row">{row.label}</th>
                      {row.values.map((value, index) => (
                        <td key={`${row.label}-${index}`}>
                          {value == null ? '—' : `${(value * 100).toFixed(2)}%`}
                        </td>
                      ))}
                      <td>{(report.big_five_threshold * 100).toFixed(0)}%</td>
                      <td>{row.pass == null ? 'N/A' : row.pass ? 'Pass' : 'Below threshold'}</td>
                    </tr>
                  ))}
                  <tr>
                    <th scope="row">Long-term debt / FCF</th>
                    <td colSpan={4}>
                      {report.debt.years_to_repay == null ? 'N/A' : `${report.debt.years_to_repay.toFixed(2)} years`}
                    </td>
                    <td>{report.debt.maximum_years} years</td>
                    <td>{report.debt.pass ? 'Pass' : 'Does not pass'}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="prospect-note">
              Long-term debt is compared with free cash flow; an unavailable or non-positive FCF cannot pass this test.
            </p>
          </section>

          <section className="prospect-panel">
            <div className="panel-heading">
              <div><div className="section-kicker">ANALYSIS TAB</div><h3>Annual analysis</h3></div>
            </div>
            <ProspectDataTable years={historyYears} rows={historyRows} currency={report.currency} />
          </section>

          <section className="prospect-panel">
            <div className="panel-heading">
              <div><div className="section-kicker">MARGINS TAB</div><h3>Margins and growth</h3></div>
            </div>
            <ProspectDataTable years={historyYears} rows={marginRows} currency={report.currency} />
            <div className="prospect-table-scroll prospect-growth-table-wrap">
              <table className="prospect-score-table">
                <thead>
                  <tr>
                    <th>Metric</th>
                    <th>{report.basis === '5Y' ? 'Long / 5Y' : 'Long / 10Y'}</th>
                    <th>5Y</th><th>3Y</th><th>1Y</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(report.margins.growth).map(([key, values]) => (
                    <tr key={key}>
                      <th scope="row">{key.replaceAll('_', ' ')}</th>
                      {growthColumns.map((column, index) => (
                        <td key={`${column.key}-${index}`}>
                          {values[column.key] == null ? '—' : `${(values[column.key]! * 100).toFixed(2)}%`}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="prospect-panel">
            <div className="panel-heading">
              <div><div className="section-kicker">FINANCIAL STATEMENTS</div><h3>Statements</h3></div>
              <div className="prospect-statement-tabs" role="tablist" aria-label="Financial statements">
                {([
                  ['income', 'Income'],
                  ['balance', 'Balance sheet'],
                  ['cash_flow', 'Cash flow'],
                ] as const).map(([key, label]) => (
                  <button
                    key={key}
                    className={activeStatement === key ? 'selected' : ''}
                    type="button"
                    role="tab"
                    aria-selected={activeStatement === key}
                    onClick={() => setActiveStatement(key)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            {statement && (
              <>
                <p className="prospect-note">{statement.units_note} Currency: {statement.currency ?? 'not available'}.</p>
                <ProspectDataTable
                  years={statement.periods}
                  rows={statement.rows}
                  currency={statement.currency}
                />
              </>
            )}
          </section>
          <p className="prospect-data-source">
            Source: {report.source}. Annual values are aligned by fiscal year; trailing-twelve-month values are excluded from historical growth.
            Updated {new Date(report.as_of).toLocaleString()}.
          </p>
        </>
      )}
    </section>
  )
}

function AnalysisSectionView({ section }: { section: AnalysisSection }) {
  const [open, setOpen] = useState(true)
  const index = ['identity', 'performance', 'price-action', 'allocation'].indexOf(section.id)
  return (
    <div className="criteria-section">
      <button className="criteria-heading" onClick={() => setOpen((value) => !value)} aria-expanded={open}>
        <span className="criteria-index">{String(index + 1).padStart(2, '0')}</span>
        <strong>{section.title}</strong>
        <span className="chevron">{open ? '−' : '+'}</span>
      </button>
      {open && (
        <div className="criteria-grid">
          {section.items.map((item, index) => (
            <MetricItem item={item} key={`${section.id}-${item.label}-${index}`} />
          ))}
        </div>
      )}
    </div>
  )
}

function MetricItem({ item }: { item: AnalysisSection['items'][number] }) {
  const isMissing = item.value == null || item.value === ''
  const value = typeof item.value === 'number' ? metricValue(item.label, item.value) : String(item.value ?? 'N/A')
  return (
    <div className={`criterion-item ${isMissing ? 'criterion-missing' : ''}`}>
      <div className="criterion-label">{item.label}</div>
      {item.source?.startsWith('http') ? (
        <a className="criterion-value news-link" href={item.source} target="_blank" rel="noreferrer">{value}<span>↗</span></a>
      ) : (
        <div className="criterion-value">{value}</div>
      )}
      {item.note && <div className="criterion-note">{item.note}</div>}
    </div>
  )
}

function metricValue(label: string, value: number): string {
  if (
    label.includes('%') ||
    label.includes('Performance') ||
    label.includes('Distance') ||
    label.includes('Short')
  ) {
    return `${value.toFixed(2)}%`
  }
  if (
    label.includes('Market cap') ||
    label.includes('Float') ||
    label.includes('Shares') ||
    label.includes('Volume')
  ) {
    return compact(value)
  }
  if (
    label.includes('Price') ||
    label.includes('Support') ||
    label.includes('Resistance') ||
    label.includes('High') ||
    label.includes('Low') ||
    label.includes('ATR') ||
    label.includes('Moving average') ||
    label.includes('Target')
  ) {
    return money(value)
  }
  return new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 }).format(value)
}

function PriceChart({
  candles,
  timeframe,
  indicatorSettings,
}: {
  candles: StockReport['history']
  timeframe: 'week' | 'day'
  indicatorSettings: StockReport['indicator_settings']
}) {
  const containerRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const candleSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const [maxHistorySnapshot, setMaxHistorySnapshot] = useState<{
    candles: StockReport['history']
    timeframe: 'week' | 'day'
    indicatorSettings: StockReport['indicator_settings']
  } | null>(null)
  const fibLinesRef = useRef<IPriceLine[]>([])
  const manualLineLinesRef = useRef<IPriceLine[]>([])
  const drawingFibRef = useRef(false)
  const firstFibPriceRef = useRef<number | null>(null)
  const drawingLineRef = useRef(false)
  const [drawingFib, setDrawingFib] = useState(false)
  const [hasFirstFibPoint, setHasFirstFibPoint] = useState(false)
  const [hasFibLevels, setHasFibLevels] = useState(false)
  const [drawingLine, setDrawingLine] = useState(false)
  const [manualLineCount, setManualLineCount] = useState(0)
  const [toolStatus, setToolStatus] = useState('')
  const safeCandles = useMemo(
    () => candles.filter((item) => item.open != null && item.high != null && item.low != null && item.close != null),
    [candles],
  )
  const defaultVisibleRange = useMemo(() => {
    if (safeCandles.length < 2) return null
    const firstCandleDate = safeCandles[0].date
    const lastCandleDate = safeCandles[safeCandles.length - 1].date
    const startDate = new Date(`${lastCandleDate}T00:00:00.000Z`)
    startDate.setUTCFullYear(startDate.getUTCFullYear() - (timeframe === 'day' ? 1 : 2))
    const requestedStartDate = startDate.toISOString().slice(0, 10)
    const visibleStartDate = requestedStartDate < firstCandleDate ? firstCandleDate : requestedStartDate
    return {
      from: visibleStartDate as Time,
      to: lastCandleDate as Time,
    }
  }, [safeCandles, timeframe])
  const isShowingMaxHistory =
    maxHistorySnapshot?.candles === candles
    && maxHistorySnapshot.timeframe === timeframe
    && maxHistorySnapshot.indicatorSettings === indicatorSettings
  const atr = useMemo(() => {
    const ranges = safeCandles.flatMap((item, index) => {
      if (index === 0) return []
      const previousClose = safeCandles[index - 1].close as number
      return [Math.max(
        (item.high as number) - (item.low as number),
        Math.abs((item.high as number) - previousClose),
        Math.abs((item.low as number) - previousClose),
      )]
    })
    const recentRanges = ranges.slice(-indicatorSettings.atr_period)
    return recentRanges.length === indicatorSettings.atr_period
      ? recentRanges.reduce((total, range) => total + range, 0) / recentRanges.length
      : null
  }, [indicatorSettings.atr_period, safeCandles])
  const relativeVolume = useMemo(() => {
    const currentVolume = safeCandles[safeCandles.length - 1]?.volume
    const priorVolumes = safeCandles
      .slice(-(indicatorSettings.average_volume_period + 1), -1)
      .flatMap((item) => item.volume == null ? [] : [item.volume])
    if (currentVolume == null || priorVolumes.length !== indicatorSettings.average_volume_period) return null
    const average = priorVolumes.reduce((total, volume) => total + volume, 0) / priorVolumes.length
    return average > 0 ? currentVolume / average : null
  }, [indicatorSettings.average_volume_period, safeCandles])

  useEffect(() => {
    const element = containerRef.current
    if (!element || safeCandles.length === 0) return
    const chart = createChart(element, {
      width: element.clientWidth,
      height: element.clientHeight || 440,
      layout: { background: { type: ColorType.Solid, color: '#0b1220' }, textColor: '#aabbd4' },
      grid: { vertLines: { color: '#17243a' }, horzLines: { color: '#17243a' } },
      rightPriceScale: { borderColor: '#263957', scaleMargins: { top: 0.08, bottom: 0.25 } },
      timeScale: { borderColor: '#263957', timeVisible: false, minBarSpacing: 0.05 },
      handleScroll: {
        mouseWheel: false,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true },
      crosshair: { vertLine: { color: '#456b9f' }, horzLine: { color: '#456b9f' } },
    })
    chartRef.current = chart
    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: '#26a69a',
      downColor: '#ef5350',
      borderUpColor: '#26a69a',
      borderDownColor: '#ef5350',
      wickUpColor: '#26a69a',
      wickDownColor: '#ef5350',
    })
    candleSeriesRef.current = candleSeries
    candleSeries.setData(
      safeCandles.map((item) => ({
        time: item.date as Time,
        open: item.open as number,
        high: item.high as number,
        low: item.low as number,
        close: item.close as number,
      })),
    )
    const movingAverage = (period: number) => {
      let total = 0
      return safeCandles.flatMap((item, index) => {
        total += item.close as number
        if (index >= period) total -= safeCandles[index - period].close as number
        return index >= period - 1
          ? [{ time: item.date as Time, value: total / period }]
          : []
      })
    }
    const movingAverageColors = ['#16a34a', '#ef4444', '#8ccfbe']
    indicatorSettings.moving_average_periods.forEach((period, index) => {
      chart.addSeries(LineSeries, {
        color: movingAverageColors[index % movingAverageColors.length],
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: false,
      }).setData(movingAverage(period))
    })

    chart.addSeries(HistogramSeries, {
      priceScaleId: 'volume',
      priceFormat: { type: 'volume' },
      lastValueVisible: false,
      priceLineVisible: false,
    }).setData(
      safeCandles.flatMap((item) =>
        item.volume == null
          ? []
          : [{
              time: item.date as Time,
              value: item.volume,
              color: (item.close ?? 0) >= (item.open ?? 0) ? 'rgba(38, 166, 154, .55)' : 'rgba(239, 83, 80, .55)',
            }],
      ),
    )
    let totalVolume = 0
    const volumes = safeCandles.flatMap((item) => item.volume == null ? [] : [item])
    const volumeAverages = volumes.flatMap((item, index) => {
      totalVolume += item.volume as number
      if (index >= indicatorSettings.average_volume_period) {
        totalVolume -= volumes[index - indicatorSettings.average_volume_period].volume as number
      }
      return index >= indicatorSettings.average_volume_period - 1
        ? [{ time: item.date as Time, value: totalVolume / indicatorSettings.average_volume_period }]
        : []
    })
    chart.addSeries(LineSeries, {
      priceScaleId: 'volume',
      color: '#f0a34f',
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: false,
    }).setData(volumeAverages)
    const handleChartClick = (param: MouseEventParams<Time>) => {
      if (!param.point) {
        if (drawingFibRef.current || drawingLineRef.current) {
          setToolStatus('Click inside the price area above the volume bars.')
        }
        return
      }
      const selectedPrice = candleSeries.coordinateToPrice(param.point.y)
      if (selectedPrice == null || !Number.isFinite(selectedPrice)) {
        setToolStatus('Click inside the price area above the volume bars.')
        return
      }
      if (drawingLineRef.current) {
        const labelIndex = manualLineLinesRef.current.length + 1
        const line = candleSeries.createPriceLine({
          price: selectedPrice,
          color: '#ffffff',
          lineWidth: 2,
          lineStyle: LineStyle.Solid,
          axisLabelVisible: true,
          title: `Line ${labelIndex}`,
        })
        manualLineLinesRef.current.push(line)
        setManualLineCount(manualLineLinesRef.current.length)
        setToolStatus(`Line ${labelIndex} added at ${money(selectedPrice)}. Click again to add another.`)
        return
      }
      if (!drawingFibRef.current) return
      if (firstFibPriceRef.current == null) {
        firstFibPriceRef.current = selectedPrice
        setHasFirstFibPoint(true)
        setToolStatus('First price selected. Click the second swing point.')
        return
      }

      const low = Math.min(firstFibPriceRef.current, selectedPrice)
      const high = Math.max(firstFibPriceRef.current, selectedPrice)
      const range = high - low
      if (range <= 0) {
        setToolStatus('Choose two different price levels.')
        return
      }

      fibLinesRef.current.forEach((line) => candleSeries.removePriceLine(line))
      const fibonacciColors = ['#94a3b8', '#14b8a6', '#22c55e', '#eab308', '#f97316', '#ef4444', '#94a3b8']
      fibLinesRef.current = indicatorSettings.fibonacci_retracement_levels.map((ratio, index) => {
        const label = `${Number((ratio * 100).toFixed(1))}%`
        return candleSeries.createPriceLine({
          price: high - range * ratio,
          color: fibonacciColors[index % fibonacciColors.length],
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: `Fib ${label}`,
        })
      })
      firstFibPriceRef.current = null
      setHasFirstFibPoint(false)
      drawingFibRef.current = false
      setDrawingFib(false)
      setHasFibLevels(fibLinesRef.current.length > 0)
      setToolStatus('Fibonacci retracement levels drawn.')
    }
    chart.subscribeClick(handleChartClick)
    chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } })
    if (defaultVisibleRange) {
      chart.timeScale().setVisibleRange(defaultVisibleRange)
    } else {
      chart.timeScale().fitContent()
    }
    const observer = new ResizeObserver((entries) => {
      const { width, height } = entries[0]?.contentRect ?? { width: 0, height: 0 }
      if (width && height) chart.applyOptions({ width, height })
    })
    observer.observe(element)
    return () => {
      chart.unsubscribeClick(handleChartClick)
      observer.disconnect()
      chartRef.current = null
      candleSeriesRef.current = null
      fibLinesRef.current = []
      manualLineLinesRef.current = []
      chart.remove()
    }
  }, [safeCandles, indicatorSettings, timeframe, defaultVisibleRange])

  return (
    <div className="chart-content">
      <div className="chart-tool-controls">
        <button
          className={`button ${isShowingMaxHistory ? 'button-primary' : 'button-outline'}`}
          type="button"
          aria-pressed={isShowingMaxHistory}
          disabled={safeCandles.length === 0}
          onClick={() => {
            const timeScale = chartRef.current?.timeScale()
            if (!timeScale) return
            if (isShowingMaxHistory) {
              if (defaultVisibleRange) timeScale.setVisibleRange(defaultVisibleRange)
              else timeScale.fitContent()
              setMaxHistorySnapshot(null)
            } else {
              timeScale.fitContent()
              setMaxHistorySnapshot({ candles, timeframe, indicatorSettings })
            }
          }}
        >
          Show max history
        </button>
        <button
          className={`button ${drawingFib ? 'button-primary' : 'button-outline'}`}
          type="button"
          aria-pressed={drawingFib}
          disabled={safeCandles.length === 0}
          onClick={() => {
            drawingLineRef.current = false
            setDrawingLine(false)
            if (drawingFib) {
              drawingFibRef.current = false
              firstFibPriceRef.current = null
              setHasFirstFibPoint(false)
              setDrawingFib(false)
              setToolStatus('Fibonacci drawing cancelled.')
              return
            }
            drawingFibRef.current = true
            firstFibPriceRef.current = null
            setHasFirstFibPoint(false)
            setDrawingFib(true)
            setToolStatus('Click the first swing point on the price chart.')
          }}
        >
          {drawingFib ? 'Cancel drawing' : 'Draw Fibonacci'}
        </button>
        <button
          className={`button ${drawingLine ? 'button-primary' : 'button-outline'}`}
          type="button"
          aria-pressed={drawingLine}
          disabled={safeCandles.length === 0}
          onClick={() => {
            const nextMode = !drawingLine
            drawingLineRef.current = nextMode
            drawingFibRef.current = false
            firstFibPriceRef.current = null
            setDrawingLine(nextMode)
            setDrawingFib(false)
            setHasFirstFibPoint(false)
            setToolStatus(nextMode ? 'Click the chart to draw a horizontal line. Click Draw line again to stop.' : 'Line drawing stopped.')
          }}
        >
          Draw line
        </button>
        <button
          className="button button-outline"
          type="button"
          disabled={!hasFibLevels && manualLineCount === 0}
          onClick={() => {
            fibLinesRef.current.forEach((line) => candleSeriesRef.current?.removePriceLine(line))
            fibLinesRef.current = []
            manualLineLinesRef.current.forEach((line) => candleSeriesRef.current?.removePriceLine(line))
            manualLineLinesRef.current = []
            setHasFibLevels(false)
            setManualLineCount(0)
            setToolStatus('Manual lines cleared.')
          }}
        >
          Clear drawings
        </button>
        <span className="chart-tool-status" aria-live="polite">
          {drawingFib && hasFirstFibPoint
            ? 'Click the second swing point.'
            : toolStatus}
        </span>
      </div>
      {safeCandles.length ? (
        <div className={`price-chart ${drawingFib || drawingLine ? 'drawing-fibonacci' : ''}`} ref={containerRef} />
      ) : (
        <div className="chart-empty">Not enough completed candles to display a chart.</div>
      )}
      <p className="chart-stats">
        {timeframe === 'day' ? 'Daily' : 'Weekly'} ATR-{indicatorSettings.atr_period}: {atr == null ? 'N/A' : money(atr)}
        {' · '}Relative volume: {relativeVolume == null ? 'N/A' : `${relativeVolume.toFixed(2)}×`}
        {' · '}Completed candles only
      </p>
    </div>
  )
}

function MiniChart({ history, positive }: { history: StockReport['history']; positive: boolean }) {
  const values = history.map((row) => row.close).filter((value): value is number => value != null)
  if (values.length < 2) return <div className="mini-chart-empty" />
  const min = Math.min(...values)
  const max = Math.max(...values)
  const spread = max - min || 1
  const points = values.map((value, index) => {
    const x = (index / (values.length - 1)) * 100
    const y = 30 - ((value - min) / spread) * 25
    return `${x},${y}`
  }).join(' ')
  return (
    <svg className="mini-chart" viewBox="0 0 100 34" preserveAspectRatio="none" aria-label="Price trend">
      <polyline points={points} fill="none" stroke={positive ? '#1fcab7' : '#ef6975'} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

function ScreenerPage({
  rules,
  watchlist,
  onAnalyze,
}: {
  rules: RulesResponse | null
  watchlist: string[]
  onAnalyze: (symbol: string) => void
}) {
  const [data, setData] = useState<ScreenerResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [refreshToken, setRefreshToken] = useState(0)
  const watchlistKey = watchlist.join(',')
  const visibleData = watchlistKey ? data : { scanned: 0, matches: [], errors: [] }
  const visibleError = watchlistKey ? error : ''
  const visibleLoading = Boolean(watchlistKey) && loading

  useEffect(() => {
    if (!rules) return
    if (!watchlistKey) return

    const controller = new AbortController()
    setLoading(true)
    setError('')
    request<ScreenerResponse>('/api/screener', {
        method: 'POST',
        signal: controller.signal,
        body: JSON.stringify({
          symbols: watchlistKey.split(','),
          filters: {
            price_mode: 'any',
            price_threshold: rules.criteria.price_below_usd,
            market_cap_bucket: null,
            min_average_volume: rules.criteria.average_volume_3m_min,
            min_short_percent: null,
            max_float_shares: rules.criteria.float_shares_watch,
            min_year_range_ratio: rules.criteria.year_range_ratio_watch,
            trend: null,
          },
        }),
      })
      .then(setData)
      .catch((requestError: Error) => {
        if (requestError.name !== 'AbortError') setError(requestError.message)
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [refreshToken, rules, watchlistKey])

  return (
    <section className="view-section">
      <div className="section-title-row">
        <div>
          <div className="section-kicker">SCREENER FILTERS</div>
          <h2>Stock screener</h2>
          <p className="section-description">Automatically scanned against configured criteria. Missing data never counts as a match.</p>
        </div>
      </div>

      <section className="screener-panel">
        <div className="panel-heading">
          <div><div className="section-kicker">DEFAULT SCREENING SETTINGS</div><h3>Applied criteria</h3></div>
          <button className="button button-outline" type="button" onClick={() => setRefreshToken((value) => value + 1)} disabled={visibleLoading || !rules || watchlist.length === 0}>
            {visibleLoading ? 'Scanning…' : 'Refresh scan'}
          </button>
        </div>
        {rules ? (
          <div className="screener-criteria-grid">
            <div><span>Price threshold</span><strong>Below {money(rules.criteria.price_below_usd)} is flagged for review</strong></div>
            <div><span>Average volume</span><strong>At least {compact(rules.criteria.average_volume_3m_min)} shares</strong></div>
            <div><span>Float</span><strong>{compact(rules.criteria.float_shares_watch)} shares or less</strong></div>
            <div><span>52-week range ratio</span><strong>{rules.criteria.year_range_ratio_watch}× or higher</strong></div>
            <div><span>Short interest</span><strong>Above {rules.criteria.short_percent_float_watch}% flagged for review</strong></div>
          </div>
        ) : <LoadingState />}
        <p className="screener-scope">Scanning {watchlist.length} symbols in your watchlist. Add or remove symbols from Watchlists to change the scan universe.</p>
      </section>

      {visibleError && <div className="error-banner">{visibleError}</div>}
      {visibleLoading && <LoadingState />}
      {visibleData && (
        <section className="results-panel">
          <div className="panel-heading">
            <div><div className="section-kicker">SCAN RESULTS</div><h3>{visibleData.matches.length} matches out of {visibleData.scanned}</h3></div>
            <span className="subtle-count">No score or probability</span>
          </div>
          {visibleData.errors.map((item) => <div className="inline-warning" key={item.symbol}>{item.symbol}: {item.message}</div>)}
          {!visibleData.matches.length ? (
            <EmptyState
              title={watchlist.length === 0 ? 'Your watchlist is empty' : 'No matches found'}
              message={watchlist.length === 0 ? 'Add stocks to your watchlist to scan them.' : 'No watchlist stocks currently meet all available criteria.'}
            />
          ) : (
            <div className="table-scroll">
              <table className="stock-table">
                <thead><tr><th>Stock</th><th>Close</th><th>Daily change</th><th>Trend</th><th>Avg. volume</th><th>Short %</th><th>52-week range</th><th /></tr></thead>
                <tbody>
                  {visibleData.matches.map((stock) => (
                    <tr key={stock.symbol}>
                      <td><button className="table-symbol" onClick={() => onAnalyze(stock.symbol)}>{stock.symbol}<small>{stock.name}</small></button></td>
                      <td>{money(stock.price)}</td>
                      <td className={(stock.change_percent ?? 0) >= 0 ? 'positive' : 'negative'}>{percent(stock.change_percent)}</td>
                      <td>{stock.trend ?? 'N/A'}</td>
                      <td>{compact(stock.average_volume_3m)}</td>
                      <td>{stock.short_percent_float == null ? 'N/A' : `${stock.short_percent_float.toFixed(1)}%`}</td>
                      <td>{stock.year_range_ratio == null ? 'N/A' : `${stock.year_range_ratio.toFixed(2)}×`}</td>
                      <td><button className="text-action" onClick={() => onAnalyze(stock.symbol)}>Analyze →</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="match-reasons">
                {visibleData.matches.map((stock) => (
                  <div key={stock.symbol}><strong>{stock.symbol}</strong>{stock.match_reasons?.join(' · ') || 'Matched selected criteria'}</div>
                ))}
              </div>
            </div>
          )}
        </section>
      )}
    </section>
  )
}

function LoadingState() {
  return <div className="loading-state"><span className="loader" />Loading market data…</div>
}

function EmptyState({ title, message }: { title: string; message: string }) {
  return <div className="empty-state"><span className="empty-mark">⌕</span><strong>{title}</strong><p>{message}</p></div>
}

export default App
