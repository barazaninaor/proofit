import { useEffect, useMemo, useState } from 'react'
import { ScanStatus, IdeaTable, type Shared } from './IdeasPage'
import { compact, money, percent, request, share, times, tone } from './lib'
import type { Criteria, IdeaMatch, Ideas, StockReport } from './types'
import { Empty, Failed, href, Loading, Section, Spark, SymbolSearch, WatchButton } from './ui'

interface Entry { match: IdeaMatch; screens: string[] }

const BIO = new Set(['Biotechnology', 'Drug Manufacturers - Specialty & Generic'])

/** The list themes of the course. Every list is filled from the daily screens. */
const THEMES: { id: string; title: string; text: string; keep: (entry: Entry, criteria: Criteria | null) => boolean }[] = [
  { id: 'all', title: 'All Ideas', text: 'Every stock that passed at least one screen.', keep: () => true },
  { id: 'several', title: 'Several Screens', text: 'Two or more course reasons at once.', keep: (e) => e.screens.length > 1 },
  { id: 'short', title: 'High Short', text: 'Many short sellers, by the limit of the spreadsheet.', keep: (e, c) => c != null && (e.match.short_percent_float ?? 0) >= c.short_percent_float_watch },
  { id: 'float', title: 'Low Float', text: 'Few shares to trade, by the limit of the spreadsheet.', keep: (e, c) => c != null && e.match.float_shares != null && e.match.float_shares < c.float_shares_watch },
  { id: 'split', title: 'Reverse Split', text: 'Reverse split in the last 60 days.', keep: (e) => e.screens.includes('Reverse Splits') },
  { id: 'ipo', title: 'IPO', text: 'Listed in the last year.', keep: (e) => e.screens.includes('New Listings') },
  { id: 'buzz', title: 'Buzz', text: 'Unusual volume and a sharp move.', keep: (e) => e.screens.includes('Buzz: Unusual Volume') },
  { id: 'bio', title: 'Bio', text: 'Biotech and smaller drug makers. The course allows up to 5% of the portfolio.', keep: (e) => BIO.has(e.match.industry ?? '') },
]

function collect(ideas: Ideas | null): Map<string, Entry> {
  const entries = new Map<string, Entry>()
  for (const screen of ideas?.screens ?? []) {
    for (const match of screen.matches) {
      const known = entries.get(match.symbol)
      if (known) known.screens.push(screen.title)
      else entries.set(match.symbol, { match, screens: [screen.title] })
    }
  }
  return entries
}

export function WatchlistsPage({ ideas, ideasError, reloadIdeas, criteria, watchlist, toggle, go }: Shared) {
  const [view, setView] = useState('mine')
  const [sector, setSector] = useState('')
  const entries = useMemo(() => collect(ideas), [ideas])
  const theme = THEMES.find((item) => item.id === view)
  const themed = [...entries.values()].filter((entry) => theme?.keep(entry, criteria)).sort((a, b) => b.screens.length - a.screens.length || b.match.score - a.match.score)
  const sectors = [...new Set(themed.map((entry) => entry.match.sector))].sort()
  const shown = themed.filter((entry) => !sector || entry.match.sector === sector)

  return (
    <div className="page">
      <h1 className="main-title">Watchlists</h1>
      <p className="lead">Your own list, and lists by the themes of the course that refill after every close.</p>
      <div className="filters" role="group" aria-label="Lists">
        <button aria-pressed={view === 'mine'} onClick={() => setView('mine')}>My List ({watchlist.length})</button>
        {THEMES.map((item) => (
          <button key={item.id} aria-pressed={view === item.id} onClick={() => { setView(item.id); setSector('') }}>
            {item.title}{ideas && ` (${[...entries.values()].filter((entry) => item.keep(entry, criteria)).length})`}
          </button>
        ))}
      </div>
      {view === 'mine' ? <MyList criteria={criteria} watchlist={watchlist} toggle={toggle} entries={entries} go={go} /> : (
        <Section title={theme?.title ?? ''} intro={theme?.text}>
          {ideasError && <Failed message={ideasError} retry={reloadIdeas} />}
          {!ideas && !ideasError && <Loading text="Reading the daily lists" />}
          {ideas && <ScanStatus ideas={ideas} />}
          {sectors.length > 1 && (
            <div className="filters" role="group" aria-label="Sectors">
              <button aria-pressed={!sector} onClick={() => setSector('')}>All Sectors</button>
              {sectors.map((name) => <button key={name} aria-pressed={sector === name} onClick={() => setSector(name)}>{name}</button>)}
            </div>
          )}
          {ideas && (shown.length
            ? <IdeaTable matches={shown.map((entry) => entry.match)} watchlist={watchlist} toggle={toggle} labels={new Map(shown.map((entry) => [entry.match.symbol, entry.screens]))} />
            : <Empty title="No stock here today" message="The list refills after the next close." />)}
          <p className="muted">Each screen keeps its 25 strongest matches. Ideas to study, not signals to buy or sell.</p>
        </Section>
      )}
    </div>
  )
}

interface HotResponse { stocks: StockReport[]; errors: { symbol: string; message: string }[]; as_of: string | null }

function MyList({ criteria, watchlist, toggle, entries, go }: Pick<Shared, 'criteria' | 'watchlist' | 'toggle' | 'go'> & { entries: Map<string, Entry> }) {
  const [reports, setReports] = useState<Record<string, StockReport>>({})
  const [failed, setFailed] = useState<{ key: string; message: string } | null>(null)
  const [attempt, setAttempt] = useState(0)
  const missing = watchlist.filter((symbol) => !reports[symbol]).slice(0, 30).join(',')
  const key = `${missing}:${attempt}`

  useEffect(() => {
    if (!missing) return
    const control = new AbortController()
    request<HotResponse>(`/api/hot?symbols=${encodeURIComponent(missing)}`, { signal: control.signal })
      .then((found) => {
        if (found.errors.length) setFailed({ key: '', message: found.errors.map((item) => `${item.symbol}: ${item.message}`).join(' ') })
        if (found.stocks.length) setReports((known) => ({ ...known, ...Object.fromEntries(found.stocks.map((stock) => [stock.symbol, stock])) }))
      })
      .catch((error: Error) => { if (error.name !== 'AbortError') setFailed({ key, message: error.message }) })
    return () => control.abort()
  }, [key, missing])

  const rows = watchlist.filter((symbol) => reports[symbol])
  return (
    <Section title="My List" intro="Add up to 30 stocks. The marks show the basic criteria of the course spreadsheet.">
      <SymbolSearch label="Add" onSelect={(symbol) => { if (!watchlist.includes(symbol)) toggle(symbol) }} />
      {failed && (failed.key === key || failed.key === '') && <Failed message={failed.message} retry={() => { setFailed(null); setAttempt(attempt + 1) }} />}
      {missing && !failed && !rows.length && <Loading text="Reading your list" />}
      {!watchlist.length && <Empty title="Your list is empty" message="Add a symbol above, or press Watch next to any idea." />}
      {rows.length > 0 && (
        <div className="table-wrap spaced">
          <table>
            <thead><tr><th>Stock</th><th>60 Sessions</th><th>Price</th><th>Day</th><th>Trend</th><th>Average Volume</th><th>Float</th><th>Range</th><th>Short</th><th>On Today's Lists</th><th><span className="hidden">Actions</span></th></tr></thead>
            <tbody>
              {rows.map((symbol) => {
                const stock = reports[symbol]
                return (
                  <tr key={symbol}>
                    <th scope="row"><a href={href('analyze', symbol)}>{symbol}</a><span className="what">{stock.name}</span></th>
                    <td><Spark values={stock.history.map((row) => row.close).filter((value) => value != null)} /></td>
                    <td>{money(stock.price)}</td>
                    <td className={tone(stock.change_percent)}>{percent(stock.change_percent, 1)}</td>
                    <td className={stock.trend === 'Rising' ? 'up' : stock.trend === 'Falling' ? 'down' : ''}>{stock.trend ?? 'N/A'}</td>
                    <td>{compact(stock.average_volume_3m)} <Meets value={stock.average_volume_3m} least={criteria?.average_volume_3m_min} /></td>
                    <td>{compact(stock.float_shares)} <Meets value={stock.float_shares} most={criteria?.float_shares_watch} /></td>
                    <td>{times(stock.year_range_ratio)} <Meets value={stock.year_range_ratio} least={criteria?.year_range_ratio_watch} /></td>
                    <td>{share(stock.short_percent_float)} <Meets value={stock.short_percent_float} least={criteria?.short_percent_float_watch} /></td>
                    <td className="wrap">{entries.get(symbol)?.screens.join(', ') ?? '–'}</td>
                    <td><WatchButton symbol={symbol} watchlist={watchlist} toggle={toggle} /></td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {rows.length > 0 && criteria && <p className="muted">✓ means the stock meets the number in the spreadsheet: volume {compact(criteria.average_volume_3m_min)}, float {compact(criteria.float_shares_watch)}, yearly range {criteria.year_range_ratio_watch}×, short {criteria.short_percent_float_watch}%. <a href={href('ideas')} onClick={() => go('ideas')}>Find More Ideas</a></p>}
    </Section>
  )
}

function Meets({ value, least, most }: { value: number | null; least?: number; most?: number }) {
  const known = value != null && (least != null || most != null)
  const met = known && (least == null || value >= least) && (most == null || value <= most)
  return <span className={met ? 'up' : 'dim'} role="img" aria-label={!known ? 'Unknown' : met ? 'Meets the spreadsheet' : 'Does not meet the spreadsheet'}>{met ? '✓' : '·'}</span>
}
