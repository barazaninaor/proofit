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
  type Time,
} from 'lightweight-charts'
import './App.css'
import type {
  AnalysisSection,
  ScreenerFilters,
  StockReport,
  SymbolMatch,
} from './types'

const API_URL = import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:8000'
const STATIC_PREVIEW = import.meta.env.VITE_STATIC_PREVIEW === 'true'
const LOCAL_WATCHLIST = 'swing-matrix-watchlist'

type Page = 'hot' | 'watchlists' | 'analyze' | 'screener'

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
  course_watchlist: string[]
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
}

const EMPTY_HOT_RESPONSE: HotResponse = { as_of: null, stocks: [], errors: [] }

interface GeminiStatus {
  configured: boolean
  model: string
  provider: string
}

interface GeminiAnalysis {
  symbol: string
  text: string
  model_used: string
  generated_at: string
}

const defaultFilters: ScreenerFilters = {
  price_mode: 'any',
  price_threshold: 10,
  market_cap_bucket: '',
  min_average_volume: 250_000,
  min_short_percent: '',
  max_float_shares: '',
  min_year_range_ratio: 2,
  trend: '',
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
  const [page, setPage] = useState<Page>('hot')
  const [rules, setRules] = useState<RulesResponse | null>(null)
  const [watchlist, setWatchlist] = useState<string[]>([])
  const [apiError, setApiError] = useState(
    STATIC_PREVIEW
      ? 'GitHub Pages hosts the frontend only. Stock data, Gemini analysis, and screening require a running backend.'
      : '',
  )
  const [selectedSymbol, setSelectedSymbol] = useState('')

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
        <button className="brand" onClick={() => setPage('hot')} aria-label="Go to home">
          <span className="brand-orb" aria-hidden="true">✦</span>
          <span className="brand-name">Proofit</span>
          <span className="brand-orb brand-orb-small" aria-hidden="true">✧</span>
        </button>
        <nav className="main-nav" aria-label="Main navigation">
          <button className={page === 'hot' ? 'active' : ''} onClick={() => setPage('hot')}>
            Hot stocks
          </button>
          <button
            className={page === 'watchlists' ? 'active' : ''}
            onClick={() => setPage('watchlists')}
          >
            Watchlists
          </button>
          <button
            className={page === 'analyze' ? 'active' : ''}
            onClick={() => setPage('analyze')}
          >
            Analyze
          </button>
          <button
            className={page === 'screener' ? 'active' : ''}
            onClick={() => setPage('screener')}
          >
            Screener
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
          <p>Research, track, and screen stocks using your swing-trading course criteria</p>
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
            symbols={rules?.watchlist ?? []}
            watchlist={watchlist}
            onAdd={addToWatchlist}
            onAnalyze={(symbol) => {
              setSelectedSymbol(symbol)
              setPage('analyze')
            }}
          />
        )}
        {page === 'watchlists' && (
          <WatchlistsPage
            watchlist={watchlist}
            courseWatchlist={rules?.course_watchlist ?? []}
            shortInterestThreshold={rules?.criteria.short_percent_float_watch ?? 10}
            maxFloat={rules?.criteria.float_shares_watch ?? 50_000_000}
            onAdd={addToWatchlist}
            onRemove={removeFromWatchlist}
            onAnalyze={(symbol) => {
              setSelectedSymbol(symbol)
              setPage('analyze')
            }}
          />
        )}
        {page === 'analyze' && (
          <AnalyzePage
            initialSymbol={selectedSymbol}
            watchlist={watchlist}
            onAdd={addToWatchlist}
          />
        )}
        {page === 'screener' && (
          <ScreenerPage
            rules={rules}
            watchlist={watchlist}
            onAnalyze={(symbol) => {
              setSelectedSymbol(symbol)
              setPage('analyze')
            }}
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
  symbols,
  watchlist,
  onAdd,
  onAnalyze,
}: {
  symbols: string[]
  watchlist: string[]
  onAdd: (symbol: string) => void
  onAnalyze: (symbol: string) => void
}) {
  const [data, setData] = useState<HotResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const refresh = useCallback(() => {
    if (!symbols.length) {
      setData({ as_of: null, stocks: [], errors: [] })
      return
    }
    setLoading(true)
    setError('')
    request<HotResponse>(`/api/hot?symbols=${encodeURIComponent(symbols.join(','))}`)
      .then(setData)
      .catch((requestError: Error) => setError(requestError.message))
      .finally(() => setLoading(false))
  }, [symbols])

  useEffect(refresh, [refresh])

  return (
    <section className="view-section">
      <div className="section-title-row">
        <div>
          <div className="section-kicker">COURSE WATCHLIST / DAILY CLOSE</div>
          <h2>Hot stocks</h2>
          <p className="section-description">
            Biggest moves among the course watchlist symbols, ranked by completed daily candles.
          </p>
        </div>
        <button className="button button-outline" onClick={refresh} disabled={loading}>
          <span className={loading ? 'refresh-icon spinning' : 'refresh-icon'}>↻</span>
          {loading ? 'Refreshing…' : 'Refresh data'}
        </button>
      </div>

      <div className="watchlist-summary">
        <div><span className="summary-label">Course symbols</span><strong>{symbols.length}</strong></div>
        <div><span className="summary-label">In your watchlists</span><strong>{watchlist.length}</strong></div>
        <div><span className="summary-label">Sorted by</span><strong>Daily move</strong></div>
        <div><span className="summary-label">Data date</span><strong>{data?.as_of ?? '—'}</strong></div>
      </div>

      {error && <div className="error-banner">{error}</div>}
      {data?.errors.map((item) => (
        <div className="inline-warning" key={item.symbol}>{item.symbol}: {item.message}</div>
      ))}
      {loading && !data && <LoadingState />}
      {!loading && data?.stocks.length === 0 && (
        <EmptyState title="No course symbols available" message="Check the API connection and refresh the course watchlist." />
      )}
      {data?.stocks.length ? (
        <StockCardGrid
          stocks={data.stocks}
          isWatching={(symbol) => watchlist.includes(symbol)}
          onAdd={onAdd}
          onAnalyze={onAnalyze}
        />
      ) : null}
    </section>
  )
}

type WatchlistView = 'mine' | 'industry' | 'short' | 'low-float'

function WatchlistsPage({
  watchlist,
  courseWatchlist,
  shortInterestThreshold,
  maxFloat,
  onAdd,
  onRemove,
  onAnalyze,
}: {
  watchlist: string[]
  courseWatchlist: string[]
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
  const sourceSymbols = view === 'mine' ? watchlist : courseWatchlist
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
    industry: 'Course examples grouped by live sector data; filter to inspect individual industries.',
    short: `Course examples with verified short interest above ${shortInterestThreshold}% of float. Missing data is excluded.`,
    'low-float': `Course examples with verified float below ${compact(maxFloat)} shares. Missing data is excluded.`,
  }

  return (
    <section className="view-section">
      <div className="section-title-row">
        <div>
          <div className="section-kicker">WATCHLISTS / COURSE-BASED VIEWS</div>
          <h2>Watchlists</h2>
          <p className="section-description">{viewDescription[view]}</p>
        </div>
        <button className="button button-outline" onClick={refresh} disabled={loading}>
          <span className={loading ? 'refresh-icon spinning' : 'refresh-icon'}>↻</span>
          {loading ? 'Refreshing…' : 'Refresh list'}
        </button>
      </div>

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
              : 'No stocks meet this course filter with the currently available data. Missing values are not guessed.'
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

function AnalyzePage({
  initialSymbol,
  watchlist,
  onAdd,
}: {
  initialSymbol: string
  watchlist: string[]
  onAdd: (symbol: string) => void
}) {
  const [query, setQuery] = useState(initialSymbol)
  const [symbol, setSymbol] = useState(initialSymbol)
  const [report, setReport] = useState<StockReport | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [suggestions, setSuggestions] = useState<SymbolMatch[]>([])
  const [suggestionNotice, setSuggestionNotice] = useState('')
  const [activeSuggestion, setActiveSuggestion] = useState(-1)

  useEffect(() => {
    if (!initialSymbol) return
    setQuery(initialSymbol)
    setSymbol(initialSymbol)
    loadReport(initialSymbol)
    // Load only when navigation passes a new selected symbol.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialSymbol])

  useEffect(() => {
    const value = query.trim()
    if (value.length < 1 || value.toUpperCase() === symbol) {
      setSuggestions([])
      setSuggestionNotice('')
      return
    }
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      request<SymbolSearchResponse>(`/api/symbols?q=${encodeURIComponent(value)}`, {
        signal: controller.signal,
      })
        .then((response) => {
          setSuggestions(response.matches.filter((match) => match.symbol.startsWith(value.toUpperCase())))
          setSuggestionNotice(response.warning ?? '')
          setActiveSuggestion(-1)
        })
        .catch((requestError: Error) => {
          if (requestError.name !== 'AbortError') {
            setSuggestions([])
            setSuggestionNotice(requestError.message)
          }
        })
    }, 250)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [query, symbol])

  async function loadReport(value: string) {
    const normalized = value.trim().toUpperCase()
    if (!normalized) return
    setLoading(true)
    setError('')
    setReport(null)
    setSymbol(normalized)
    try {
      setReport(await request<StockReport>(`/api/stocks/${encodeURIComponent(normalized)}`))
    } catch (requestError) {
      setError((requestError as Error).message)
    } finally {
      setLoading(false)
    }
  }

  function chooseSuggestion(match: SymbolMatch) {
    setQuery(match.symbol)
    setSuggestions([])
    void loadReport(match.symbol)
  }

  function onSearchKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActiveSuggestion((value) => Math.min(value + 1, suggestions.length - 1))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveSuggestion((value) => Math.max(value - 1, 0))
    } else if (event.key === 'Enter') {
      event.preventDefault()
      const selected = suggestions[activeSuggestion]
      if (selected) chooseSuggestion(selected)
      else void loadReport(query)
    } else if (event.key === 'Escape') {
      setSuggestions([])
    }
  }

  return (
    <section className="view-section">
      <div className="section-title-row">
        <div>
          <div className="section-kicker">STOCK RESEARCH / COURSE CHECKLIST</div>
          <h2>Analyze a stock</h2>
          <p className="section-description">A complete research card based on the supplied stock-selection criteria.</p>
        </div>
      </div>

      <div className="search-panel">
        <div className="search-field-wrap">
          <label htmlFor="symbol-search">Stock symbol</label>
          <div className="search-field">
            <span className="search-icon">⌕</span>
            <input
              id="symbol-search"
              value={query}
              onChange={(event) => setQuery(event.target.value.toUpperCase())}
              onKeyDown={onSearchKeyDown}
              placeholder="e.g. AAPL"
              autoComplete="off"
              aria-autocomplete="list"
              aria-expanded={suggestions.length > 0}
            />
            <button className="button button-primary" onClick={() => void loadReport(query)} disabled={loading}>
              {loading ? 'Loading…' : 'Analyze'}
            </button>
          </div>
          {suggestions.length > 0 && (
            <ul className="suggestion-list" role="listbox">
              {suggestions.map((match, index) => (
                <li key={match.symbol}>
                  <button
                    className={activeSuggestion === index ? 'suggestion-active' : ''}
                    role="option"
                    aria-selected={activeSuggestion === index}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => chooseSuggestion(match)}
                  >
                    <strong>{match.symbol}</strong>
                    <span>{match.name}</span>
                    <small>{match.exchange}</small>
                  </button>
                </li>
              ))}
            </ul>
          )}
          <span className={suggestionNotice ? 'field-hint search-notice' : 'field-hint'}>
            {suggestionNotice || 'Autocomplete shows stocks whose symbols start with the letters you type.'}
          </span>
        </div>
      </div>

      {error && <div className="error-banner">{error}</div>}
      {loading && <LoadingState />}
      {!report && !loading && !error && (
        <EmptyState title="Search for a symbol to get started" message="The research card covers market data, valuation, trend, events, and personal planning notes." />
      )}
      {report && (
        <StockAnalysis
          key={report.symbol}
          report={report}
          isWatching={watchlist.includes(report.symbol)}
          onAdd={() => onAdd(report.symbol)}
        />
      )}
    </section>
  )
}

function StockAnalysis({
  report,
  isWatching,
  onAdd,
}: {
  report: StockReport
  isWatching: boolean
  onAdd: () => void
}) {
  const [timeframe, setTimeframe] = useState<'week' | 'day'>('week')
  const [notes, setNotes] = useState<Record<string, string>>({})
  const [geminiStatus, setGeminiStatus] = useState<GeminiStatus | null>(null)
  const [geminiStatusError, setGeminiStatusError] = useState('')
  const [geminiAnalysis, setGeminiAnalysis] = useState<GeminiAnalysis | null>(null)
  const [geminiLoading, setGeminiLoading] = useState(false)
  const [geminiError, setGeminiError] = useState('')
  const metrics = [
    { label: 'Closing price', value: money(report.price), change: percent(report.change_percent) },
    { label: 'Average volume', value: compact(report.average_volume_3m), change: '3 months' },
    { label: 'Short % of float', value: report.short_percent_float == null ? 'N/A' : `${report.short_percent_float.toFixed(2)}%`, change: 'Latest snapshot' },
    { label: '52-week range', value: report.year_range_ratio == null ? 'N/A' : `${report.year_range_ratio.toFixed(2)}×`, change: 'High / low' },
  ]

  useEffect(() => {
    try {
      const stored = localStorage.getItem(`swing-notes-${report.symbol}`)
      setNotes(stored ? (JSON.parse(stored) as Record<string, string>) : {})
    } catch {
      setNotes({})
    }
  }, [report.symbol])

  useEffect(() => {
    let active = true
    request<GeminiStatus>('/api/ai/status')
      .then((status) => {
        if (active) setGeminiStatus(status)
      })
      .catch((requestError: Error) => {
        if (active) setGeminiStatusError(requestError.message)
      })
    return () => {
      active = false
    }
  }, [])

  function updateNote(key: string, value: string) {
    setNotes((current) => {
      const updated = { ...current, [key]: value }
      localStorage.setItem(`swing-notes-${report.symbol}`, JSON.stringify(updated))
      return updated
    })
  }

  async function generateGeminiAnalysis() {
    setGeminiLoading(true)
    setGeminiError('')
    setGeminiAnalysis(null)
    const personalNotes = Object.entries(notes)
      .filter(([, value]) => value.trim())
      .map(([key, value]) => `${key}: ${value.trim()}`)
      .join('\n')
    try {
      setGeminiAnalysis(
        await request<GeminiAnalysis>(
          `/api/stocks/${encodeURIComponent(report.symbol)}/ai-analysis`,
          {
            method: 'POST',
            body: JSON.stringify({ notes: personalNotes }),
          },
        ),
      )
    } catch (requestError) {
      setGeminiError((requestError as Error).message)
    } finally {
      setGeminiLoading(false)
    }
  }

  const candles = timeframe === 'week' ? report.weekly_history : report.history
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

        <section className="chart-panel">
          <div className="panel-heading">
            <div>
              <div className="section-kicker">CLOSED CANDLES ONLY</div>
              <h3>Price chart</h3>
            </div>
            <div className="segmented-control">
              <button className={timeframe === 'week' ? 'selected' : ''} onClick={() => setTimeframe('week')}>Weekly · Trend</button>
              <button className={timeframe === 'day' ? 'selected' : ''} onClick={() => setTimeframe('day')}>Daily · Timing</button>
            </div>
          </div>
          <PriceChart
            candles={candles}
            timeframe={timeframe}
            pivotLevels={report.pivot_levels}
            indicatorSettings={report.indicator_settings}
          />
          <div className="chart-legend">
            <span><i className="legend-up" /> Up</span>
            <span><i className="legend-down" /> Down</span>
            {report.indicator_settings.moving_average_periods.map((period, index) => (
              <span key={period}><i className={index === 0 ? 'legend-sma50' : 'legend-sma200'} /> SMA {period}</span>
            ))}
            <span><i className="legend-support" /> {report.indicator_settings.support_resistance_period}-bar support</span>
            <span><i className="legend-resistance" /> {report.indicator_settings.support_resistance_period}-bar resistance</span>
            {timeframe === 'day' && <span><i className="legend-pivot" /> Prior-session pivots</span>}
            {timeframe === 'day' && <span><i className="legend-volume-average" /> {report.indicator_settings.average_volume_period}-day volume average</span>}
            <small>Daily ATR-{report.indicator_settings.atr_period}: {report.atr14 == null ? 'N/A' : money(report.atr14)} · Daily relative volume: {report.relative_volume == null ? 'N/A' : `${report.relative_volume}×`} · Completed candles only</small>
          </div>
          <p className="chart-method-note">
            EMA is not used for swing trading per the course. VWAP needs transaction-level volume, and Fibonacci needs verified anchor points; neither is estimated from daily bars.
          </p>
        </section>

        <section className="ai-analysis-panel" aria-live="polite">
          <div className="panel-heading">
            <div>
              <div className="section-kicker">GEMINI · COURSE-BASED REVIEW</div>
              <h3>AI analysis across the full research card</h3>
            </div>
            <button
              className="button button-primary"
              onClick={() => void generateGeminiAnalysis()}
              disabled={geminiLoading || geminiStatus?.configured !== true}
            >
              {geminiLoading ? 'Analyzing…' : 'Generate Gemini analysis'}
            </button>
          </div>
          <p className="ai-disclosure">
            Informational research only—not investment advice. Only when you click Generate, Proofit sends this stock report, your saved notes, and the complete course textbook to Google Gemini. Gemini explains every research-card section; unavailable source data remains unavailable.
          </p>
          {geminiStatusError && <div className="error-banner">{geminiStatusError}</div>}
          {geminiStatus?.configured === false && (
            <div className="ai-setup-note">
              Gemini is not configured. Add your key to the project’s local <code>.env</code> file as <code>GEMINI_API_KEY</code>, then restart the backend. Never paste the key into chat or frontend code.
            </div>
          )}
          {geminiError && <div className="error-banner">{geminiError}</div>}
          {geminiAnalysis && (
            <div className="ai-analysis-result">
              <div className="ai-result-meta">{geminiAnalysis.model_used} · Generated {new Date(geminiAnalysis.generated_at).toLocaleString()}</div>
              <pre>{geminiAnalysis.text}</pre>
            </div>
          )}
        </section>

        <section className="analysis-sections">
          <div className="panel-heading section-list-heading">
            <div><div className="section-kicker">DIGITAL RESEARCH CARD</div><h3>Complete analysis</h3></div>
            <span className="subtle-count">{report.analysis_sections.reduce((total, section) => total + section.items.length, 0)} criteria</span>
          </div>
          {report.analysis_sections.map((section) => (
            <AnalysisSectionView key={section.id} section={section} />
          ))}
        </section>
      </div>

      <aside className="analysis-aside">
        <div className="aside-card">
          <h3>Main points to consider</h3>
          <div className="status-row"><span>Trend</span><strong className={report.trend === 'Rising' ? 'positive' : report.trend === 'Falling' ? 'negative' : ''}>{report.trend ?? 'N/A'}</strong></div>
          <div className="status-row"><span>Market cap</span><strong>{report.market_cap_class ?? 'N/A'}</strong></div>
          <div className="status-row"><span>Price below $10</span><strong>{report.price == null ? 'N/A' : report.price < 10 ? 'Yes' : 'No'}</strong></div>
          <div className="status-row"><span>Average volume ≥ 250K</span><strong>{report.average_volume_3m == null ? 'N/A' : report.average_volume_3m >= 250_000 ? 'Yes' : 'No'}</strong></div>
          <div className="status-row"><span>Short interest above 10%</span><strong>{report.short_percent_float == null ? 'N/A' : report.short_percent_float > 10 ? 'Yes' : 'No'}</strong></div>
          <p className="aside-footnote">Criteria summary only — not a score or trade signal.</p>
        </div>
        <div className="aside-card notes-card">
          <div className="section-kicker">YOUR RESEARCH</div>
          <h3>Research notes</h3>
          <label>SWOT / Company overview<textarea value={notes.swot ?? ''} onChange={(event) => updateNote('swot', event.target.value)} placeholder="Add your own research…" /></label>
          <label>Competitors and comparison<textarea value={notes.competitors ?? ''} onChange={(event) => updateNote('competitors', event.target.value)} placeholder="Competitors, relative size, and performance…" /></label>
          <label>Trade plan / portfolio adjustments<textarea value={notes.plan ?? ''} onChange={(event) => updateNote('plan', event.target.value)} placeholder="Personal planning only — not a recommendation…" /></label>
          <small>Saved locally in your browser.</small>
        </div>
      </aside>
    </div>
  )
}

function AnalysisSectionView({ section }: { section: AnalysisSection }) {
  const [open, setOpen] = useState(true)
  return (
    <div className="criteria-section">
      <button className="criteria-heading" onClick={() => setOpen((value) => !value)} aria-expanded={open}>
        <span className="criteria-index">{section.id === 'identity' ? '01' : section.id === 'performance' ? '02' : section.id === 'company' ? '03' : section.id === 'price-action' ? '04' : section.id === 'allocation' ? '05' : '06'}</span>
        <strong>{section.title}</strong>
        <span className="criteria-count">{section.items.length} items</span>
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
  pivotLevels,
  indicatorSettings,
}: {
  candles: StockReport['history']
  timeframe: 'week' | 'day'
  pivotLevels: StockReport['pivot_levels']
  indicatorSettings: StockReport['indicator_settings']
}) {
  const containerRef = useRef<HTMLDivElement>(null)
  const safeCandles = useMemo(
    () => candles.filter((item) => item.open != null && item.high != null && item.low != null && item.close != null),
    [candles],
  )

  useEffect(() => {
    const element = containerRef.current
    if (!element || safeCandles.length === 0) return
    const chart = createChart(element, {
      width: element.clientWidth,
      height: 360,
      layout: { background: { type: ColorType.Solid, color: '#0b1220' }, textColor: '#aabbd4' },
      grid: { vertLines: { color: '#17243a' }, horzLines: { color: '#17243a' } },
      rightPriceScale: { borderColor: '#263957', scaleMargins: { top: 0.08, bottom: 0.25 } },
      timeScale: { borderColor: '#263957', timeVisible: false },
      crosshair: { vertLine: { color: '#456b9f' }, horzLine: { color: '#456b9f' } },
    })
    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: '#4e9aff',
      downColor: '#ef6975',
      borderUpColor: '#4e9aff',
      borderDownColor: '#ef6975',
      wickUpColor: '#4e9aff',
      wickDownColor: '#ef6975',
    })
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
    const movingAverageColors = ['#57a4ff', '#ae8cff', '#8ccfbe']
    indicatorSettings.moving_average_periods.forEach((period, index) => {
      chart.addSeries(LineSeries, {
        color: movingAverageColors[index % movingAverageColors.length],
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: false,
      }).setData(movingAverage(period))
    })

    const recent = safeCandles.slice(-indicatorSettings.support_resistance_period)
    const lineForLevel = (value: number | null) =>
      value == null
        ? []
        : recent.map((item) => ({ time: item.date as Time, value }))
    const support = recent.length === indicatorSettings.support_resistance_period
      ? Math.min(...recent.map((item) => item.low as number))
      : null
    const resistance = recent.length === indicatorSettings.support_resistance_period
      ? Math.max(...recent.map((item) => item.high as number))
      : null
    chart.addSeries(LineSeries, { color: '#55c6ae', lineWidth: 1, priceLineVisible: false, lastValueVisible: false })
      .setData(lineForLevel(support))
    chart.addSeries(LineSeries, { color: '#f0a34f', lineWidth: 1, priceLineVisible: false, lastValueVisible: false })
      .setData(lineForLevel(resistance))

    if (timeframe === 'day') {
      const pivotValues = [
        pivotLevels.pivot,
        pivotLevels.r1,
        pivotLevels.r2,
        pivotLevels.s1,
        pivotLevels.s2,
      ]
      pivotValues.forEach((value) => {
        chart.addSeries(LineSeries, {
          color: '#d8c96a',
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
        }).setData(lineForLevel(value))
      })
    }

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
              color: (item.close ?? 0) >= (item.open ?? 0) ? '#294e78' : '#57333d',
            }],
      ),
    )
    if (timeframe === 'day') {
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
    }
    chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } })
    chart.timeScale().fitContent()
    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width
      if (width) chart.applyOptions({ width })
    })
    observer.observe(element)
    return () => {
      observer.disconnect()
      chart.remove()
    }
  }, [safeCandles, timeframe, pivotLevels, indicatorSettings])

  return safeCandles.length ? <div className="price-chart" ref={containerRef} /> : <div className="chart-empty">Not enough completed candles to display a chart.</div>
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
  const [filters, setFilters] = useState<ScreenerFilters>(defaultFilters)
  const [data, setData] = useState<ScreenerResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!rules) return
    setFilters((current) => ({
      ...current,
      price_threshold: rules.criteria.price_below_usd,
      min_average_volume: rules.criteria.average_volume_3m_min,
      min_year_range_ratio: rules.criteria.year_range_ratio_watch,
    }))
  }, [rules])

  function setFilter<K extends keyof ScreenerFilters>(key: K, value: ScreenerFilters[K]) {
    setFilters((current) => ({ ...current, [key]: value }))
  }

  async function runScreener(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setLoading(true)
    setError('')
    try {
      const response = await request<ScreenerResponse>('/api/screener', {
        method: 'POST',
        body: JSON.stringify({
          symbols: watchlist,
          filters: {
            ...filters,
            min_average_volume:
              filters.min_average_volume === '' ? null : Number(filters.min_average_volume),
            min_short_percent: filters.min_short_percent === '' ? null : Number(filters.min_short_percent),
            max_float_shares: filters.max_float_shares === '' ? null : Number(filters.max_float_shares),
            min_year_range_ratio:
              filters.min_year_range_ratio === '' ? null : Number(filters.min_year_range_ratio),
            market_cap_bucket: filters.market_cap_bucket || null,
            trend: filters.trend || null,
          },
        }),
      })
      setData(response)
    } catch (requestError) {
      setError((requestError as Error).message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className="view-section">
      <div className="section-title-row">
        <div>
          <div className="section-kicker">COURSE-BASED FILTERS</div>
          <h2>Stock screener</h2>
          <p className="section-description">Choose filters from the supplied course criteria. Missing data never counts as a match.</p>
        </div>
      </div>

      <form className="screener-panel" onSubmit={(event) => void runScreener(event)}>
        <div className="filter-grid">
          <label className="filter-control">
            <span>Price range</span>
            <select value={filters.price_mode} onChange={(event) => setFilter('price_mode', event.target.value as ScreenerFilters['price_mode'])}>
              <option value="any">Any price</option>
              <option value="below">Below ${filters.price_threshold}</option>
              <option value="above">${filters.price_threshold} and above</option>
            </select>
            <small>The course flags stocks below $10 for special consideration.</small>
          </label>
          <label className="filter-control">
            <span>Market capitalization</span>
            <select value={filters.market_cap_bucket} onChange={(event) => setFilter('market_cap_bucket', event.target.value)}>
              <option value="">All categories</option>
              <option value="Mega Cap">Mega · over $100B</option>
              <option value="Large Cap">Large · $10B–$100B</option>
              <option value="Medium Cap">Medium · $2B–$10B</option>
              <option value="Small Cap">Small · $250M–$2B</option>
              <option value="Tiny Cap">Tiny · below $250M</option>
            </select>
            <small>Market-cap ranges from the supplied criteria sheet.</small>
          </label>
          <label className="filter-control">
            <span>Minimum average volume (3 months)</span>
            <input type="number" min="0" step="50000" value={filters.min_average_volume} onChange={(event) => setFilter('min_average_volume', event.target.value === '' ? '' : Number(event.target.value))} />
            <small>The course specifies 250,000 shares per day.</small>
          </label>
          <label className="filter-control">
            <span>Minimum short interest (% of float)</span>
            <input type="number" min="0" step="1" placeholder="No minimum" value={filters.min_short_percent} onChange={(event) => setFilter('min_short_percent', event.target.value === '' ? '' : Number(event.target.value))} />
            <small>Above 10% is flagged as volatile in the course.</small>
          </label>
          <label className="filter-control">
            <span>Maximum float</span>
            <select value={filters.max_float_shares} onChange={(event) => setFilter('max_float_shares', event.target.value === '' ? '' : Number(event.target.value))}>
              <option value="">No maximum</option>
              {(rules?.criteria.max_filter_options.float_shares ?? [50_000_000, 30_000_000, 10_000_000]).map((value) => (
                <option key={value} value={value}>{compact(value)} shares or fewer</option>
              ))}
            </select>
            <small>The course highlights float below 50M, especially below 10M.</small>
          </label>
          <label className="filter-control">
            <span>Minimum 52-week range ratio</span>
            <input type="number" min="0" step="0.1" value={filters.min_year_range_ratio} onChange={(event) => setFilter('min_year_range_ratio', event.target.value === '' ? '' : Number(event.target.value))} />
            <small>52-week high ÷ low; 2× or higher.</small>
          </label>
          <label className="filter-control">
            <span>Trend direction</span>
            <select value={filters.trend} onChange={(event) => setFilter('trend', event.target.value)}>
              <option value="">Any trend</option>
              <option value="Rising">Rising</option>
              <option value="Falling">Falling</option>
              <option value="Mixed">Mixed</option>
            </select>
            <small>Calculated using SMA50 and SMA200.</small>
          </label>
        </div>
        <div className="screener-footer">
          <span>Scanning {watchlist.length} symbols in your watchlist.</span>
          <button className="button button-primary" type="submit" disabled={loading || watchlist.length === 0}>
            {loading ? 'Scanning…' : 'Run screener'} <span>→</span>
          </button>
        </div>
      </form>

      {error && <div className="error-banner">{error}</div>}
      {data && (
        <section className="results-panel">
          <div className="panel-heading">
            <div><div className="section-kicker">SCAN RESULTS</div><h3>{data.matches.length} matches out of {data.scanned}</h3></div>
            <span className="subtle-count">No score or probability</span>
          </div>
          {data.errors.map((item) => <div className="inline-warning" key={item.symbol}>{item.symbol}: {item.message}</div>)}
          {!data.matches.length ? (
            <EmptyState title="No matches found" message="Adjust your filters or add symbols to your watchlist." />
          ) : (
            <div className="table-scroll">
              <table className="stock-table">
                <thead><tr><th>Stock</th><th>Close</th><th>Daily change</th><th>Trend</th><th>Avg. volume</th><th>Short %</th><th>52-week range</th><th /></tr></thead>
                <tbody>
                  {data.matches.map((stock) => (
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
                {data.matches.map((stock) => (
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
