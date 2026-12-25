import { Fragment, useEffect, useMemo, useState, type ReactNode } from 'react'
import { ScanStatus, Why, type Shared } from './IdeaTable'
import { compact, money, percent, request, times, tone } from './lib'
import { describe, FILTERS, passes, readFilters, type Filter, type Filters, type Range, type Row, type Value } from './screenerFilters'
import { Empty, Failed, href, link, Loading, Section, WatchButton } from './ui'

interface Preset { id: string; title: string; group: string; lesson: string; text: string; filters: Filters }
interface Answer { session: string | null; candles_read: number; columns: (keyof Row)[]; rows: unknown[][]; presets: Preset[] }
interface Table { session: string | null; candles: number; rows: Row[]; presets: Preset[] }

/** Where the Knowledge page explains each preset. */
const TOPICS: Record<string, string> = {
  'gap-up-volume': 'gap-check', 'gap-at-high': 'gap-check', 'gap-beaten-down': 'gap-against', 'gap-down': 'gap-check',
  'volume-up': 'volume-price', 'high-on-volume': 'breakout', 'second-day': 'gap-reasons', 'quiet-buying': 'volume-price', 'low-float-volume': 'small-momentum', 'shorts-on-volume': 'squeeze',
  breakout: 'breakout', gap: 'gap-check', flag: 'patterns', pullback: 'retest', 'golden-cross': 'averages', squeeze: 'squeeze', covering: 'covering', 'low-float': 'small-momentum',
  'unusual-volume': 'volume-price', ipo: 'ipo-entry', 'reverse-split': 'splits', earnings: 'gap-reasons', growth: 'growth-value',
}
const PAGE = 50
const GROUPS = ['Descriptive', 'Volume and Gaps', 'Chart', 'Shares'] as const
/** The table changes once a day, so it stays in memory while the site is open. */
let saved: Table | null = null

type Column = [key: keyof Row, title: string, show: (row: Row) => ReactNode]
const plain = (key: keyof Row, title: string, show: (value: number | null) => string): Column => [key, title, (row) => show(row[key] as number | null)]
const move = (key: keyof Row, title: string): Column => [key, title, (row) => <span className={tone(row[key] as number | null)}>{percent(row[key] as number | null, 1)}</span>]

const PRICE = plain('price', 'Price', money), CHANGE = move('change', 'Change'), RELATIVE = plain('relative_volume', 'Rel. Volume', times)
const HIGH = plain('below_high', 'From High', (value) => value == null ? 'N/A' : `−${value.toFixed(1)}%`)
const FLOAT: Column = ['float_shares', 'Float', (row) => row.float_shares == null && row.shares_outstanding != null ? <span className="muted" title="The float is unknown. This is the number of all shares, and the float is not larger.">≤ {compact(row.shares_outstanding)}</span> : compact(row.float_shares)]
const SHORT: Column = ['short_percent', 'Short', (row) => row.short_percent != null ? `${row.short_percent.toFixed(1)}%` : row.short_at_least != null ? `≥ ${row.short_at_least}%` : <span className="muted" title="Read only for stocks that came close to a course setup">N/A</span>]
const VIEWS: Record<string, Column[]> = {
  Overview: [['sector', 'Sector', (row) => row.sector], plain('market_cap', 'Market Cap', compact), PRICE, CHANGE, move('gap', 'Gap'), RELATIVE, HIGH, FLOAT, SHORT],
  Momentum: [PRICE, move('gap', 'Gap'), ['gap_open', 'Gap Now', (row) => !row.gap || row.gap_open == null || Math.abs(row.gap) < 1 ? '–' : row.gap_open ? 'Open' : 'Closed'], move('from_open', 'From Open'), CHANGE, plain('close_position', 'Close in Day', (value) => value == null ? 'N/A' : `${Math.round(value * 100)}%`), RELATIVE, move('week', 'Week'), move('month', 'Month'), move('quarter', 'Quarter')],
  Chart: [PRICE, CHANGE, ['trend', 'Trend', (row) => <span className={row.trend === 'Rising' ? 'up' : row.trend === 'Falling' ? 'down' : ''}>{row.trend ?? 'N/A'}</span>], move('from_sma50', 'From SMA50'), move('from_sma200', 'From SMA200'), HIGH, move('above_low', 'From Low'), plain('year_range', 'Yearly Range', times), plain('daily_range', 'Daily Range', (value) => value == null ? 'N/A' : `${value.toFixed(1)}%`)],
  Shares: [PRICE, plain('market_cap', 'Market Cap', compact), plain('shares_outstanding', 'All Shares', compact), FLOAT, SHORT, plain('volume', 'Volume', compact), plain('average_volume', 'Avg. Volume', compact), RELATIVE, plain('days_listed', 'Listed', (value) => value == null ? 'N/A' : value < 730 ? `${value} days` : `${Math.floor(value / 365)} years`), plain('days_to_report', 'Reports In', (value) => value == null ? 'N/A' : `${value} days`)],
}

export function ScreenerPage({ query, ideas, watchlist, toggle }: Shared & { query: string }) {
  const [table, setTable] = useState(saved)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const session = ideas?.session
  useEffect(() => {
    if (saved && (!session || saved.session === session)) return
    let active = true
    request<Answer>('/api/screener').then((answer) => {
      saved = {
        session: answer.session, candles: answer.candles_read, presets: answer.presets,
        rows: answer.rows.map((row) => Object.fromEntries(answer.columns.map((name, index) => [name, row[index]])) as unknown as Row),
      }
      if (active) setTable(saved)
    }).catch((failure: Error) => { if (active) setError(failure.message) })
    return () => { active = false }
  }, [session, attempt])

  return (
    <div className="page wide">
      <h1 className="main-title">Screener</h1>
      <p className="lead">Filter the US market by the rules of the course. Start from a preset, then change any filter.</p>
      {ideas && <ScanStatus ideas={ideas} />}
      {!table && !error && <Loading text="Reading the market table" note="About a minute more if the server was asleep." />}
      {!table && error && <Failed message={error} retry={() => { setError(''); setAttempt(attempt + 1) }} />}
      {table && !table.rows.length && <Empty title="The table is not ready yet" message="It is saved with the next daily scan, after the US market closes." />}
      {table && table.rows.length > 0 && <Results table={table} query={query} ideas={ideas} watchlist={watchlist} toggle={toggle} />}
    </div>
  )
}

function Results({ table, query, ideas, watchlist, toggle }: { table: Table; query: string } & Pick<Shared, 'ideas' | 'watchlist' | 'toggle'>) {
  const first = useMemo(() => {
    const params = new URLSearchParams(query)
    const preset = table.presets.find((item) => item.id === params.get('preset'))
    return { filters: preset?.filters ?? readFilters(params.get('f')), sort: params.get('sort') }
  }, [query, table])
  const [filters, setFilters] = useState<Filters>(first.filters)
  const [group, setGroup] = useState<string>('Volume and Gaps')
  const [view, setView] = useState('Overview')
  const [sort, setSort] = useState<string | null>(first.sort)
  const [page, setPage] = useState(0)
  const [open, setOpen] = useState<string | null>(null)

  const same = JSON.stringify(filters)
  const preset = table.presets.find((item) => JSON.stringify(item.filters) === same)
  // The link in the address bar always opens the same table, so Back returns to it.
  useEffect(() => {
    const params: Record<string, string> = preset ? { preset: preset.id } : same === '{}' ? {} : { f: same }
    if (sort) params.sort = sort
    window.history.replaceState(null, '', Object.keys(params).length ? link('screener', params) : href('screener'))
  }, [preset, same, sort])

  const counts = useMemo(() => new Map(table.presets.map((item) => [item.id, table.rows.filter((row) => passes(row, item.filters)).length])), [table])
  const names = useMemo<Record<string, [string, string][]>>(() => {
    const list = (key: 'sector' | 'exchange') => [...new Set(table.rows.map((row) => row[key]))].filter((name) => name != null).sort().map((name): [string, string] => [name, name])
    return { sector: list('sector'), exchange: list('exchange'), setup: table.presets.filter((item) => item.group === 'Course Setups').map((item) => [item.id, item.title]) }
  }, [table])

  const order = sort ?? (same === '{}' ? '-market_cap' : '-relative_volume')
  const found = useMemo(() => {
    const key = order.replace('-', '') as keyof Row
    const down = order.startsWith('-') ? -1 : 1
    return table.rows.filter((row) => passes(row, filters)).sort((a, b) => {
      const x = a[key], y = b[key]
      if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1
      return (typeof x === 'string' ? x.localeCompare(y as string) : Number(x) - Number(y)) * down
    })
  }, [table, filters, order])

  const apply = (next: Filters) => { setFilters(next); setPage(0); setOpen(null) }
  const change = (id: string, value: Value | null) => {
    const { [id]: _old, ...rest } = filters
    if (id === 'setup') delete rest.setup_day
    apply(value == null ? rest : { ...rest, [id]: value })
  }
  const active = FILTERS.filter((filter) => filter.id in filters)
  const setup = typeof filters.setup === 'string' ? filters.setup : null
  const matches = new Map(ideas?.screens.find((screen) => screen.id === setup)?.matches.map((match) => [match.symbol, match]))
  const columns = VIEWS[view]
  const pages = Math.ceil(found.length / PAGE)

  return (
    <>
      {[...new Set(table.presets.map((item) => item.group))].map((name) => (
        <div className="presets" key={name}>
          <h2>{name}</h2>
          <div className="filters">
            {table.presets.filter((item) => item.group === name).map((item) => (
              <button key={item.id} aria-pressed={item === preset} onClick={() => apply(item === preset ? {} : item.filters)}>{item.title} ({counts.get(item.id)})</button>
            ))}
          </div>
        </div>
      ))}

      <Section title="Filters">
        <div className="filters" role="group" aria-label="Filter groups">
          {GROUPS.map((name) => {
            const used = active.filter((filter) => filter.group === name).length
            return <button key={name} aria-pressed={group === name} onClick={() => setGroup(name)}>{name}{used > 0 && ` (${used})`}</button>
          })}
        </div>
        <div className="filter-grid">
          {FILTERS.filter((filter) => filter.group === group).map((filter) => (
            <Pick key={filter.id} filter={filter} names={names[filter.id] ?? filter.names ?? []} value={filters[filter.id]} change={(value) => change(filter.id, value)} />
          ))}
        </div>
        {active.length > 0 && (
          <div className="chips start">
            {active.map((filter) => (
              <button key={filter.id} onClick={() => change(filter.id, null)} aria-label={`Remove the ${filter.label} filter`}>
                {filter.label}: {describe(filter, filters[filter.id], names[filter.id] ?? filter.names ?? [])} ✕
              </button>
            ))}
            {'setup_day' in filters && <span>1 to 2 sessions ago</span>}
            <button className="reset" onClick={() => apply({})}>Reset All</button>
          </div>
        )}
      </Section>

      <Section title={preset?.title ?? (active.length ? 'Your Filters' : 'All Stocks')} intro={preset?.text}>
        <p className="muted">{preset && `${preset.lesson}${/^Lesson/.test(preset.lesson) ? ' of the course' : ''}. `}{found.length.toLocaleString('en-US')} of {table.rows.length.toLocaleString('en-US')} stocks.{preset && TOPICS[preset.id] && <> <a href={link('knowledge', { topic: TOPICS[preset.id] })}>Read the Lesson</a></>}</p>
        <div className="toggle" role="group" aria-label="Columns">
          {Object.keys(VIEWS).map((name) => <button key={name} aria-pressed={view === name} onClick={() => setView(name)}>{name}</button>)}
        </div>
        {!found.length ? <Empty title="No stock passed" message="On a quiet day few stocks pass the volume rules. Remove a filter to see more, or wait: the course prefers no trade over a weak one." /> : (
          <div className="table-wrap">
            <table>
              <thead><tr>
                <Head id="symbol" title="Stock" order={order} setSort={setSort} />
                {columns.map(([key, title]) => <Head key={key} id={key} title={title} order={order} setSort={setSort} />)}
                <th>{setup ? 'Factors' : 'Setups'}</th><th><span className="hidden">Actions</span></th>
              </tr></thead>
              <tbody>
                {found.slice(page * PAGE, (page + 1) * PAGE).map((row) => {
                  const match = matches.get(row.symbol)
                  return (
                    <Fragment key={row.symbol}>
                      <tr>
                        <th scope="row"><a href={href('analyze', row.symbol)}>{row.symbol}</a><span className="what">{row.name}</span></th>
                        {columns.map(([key, , show]) => <td key={key}>{show(row)}</td>)}
                        <td className={setup ? '' : 'wrap'}>
                          {!setup ? row.setups.map(([id]) => names.setup.find(([name]) => name === id)?.[1]).join(', ') || '–' : match ? (
                            <button className="sort" aria-expanded={open === row.symbol} onClick={() => setOpen(open === row.symbol ? null : row.symbol)}>{match.score} of {match.factors.length} {open === row.symbol ? '▴' : '▾'}</button>
                          ) : <a href={href('analyze', row.symbol)}>See Stock Page</a>}
                        </td>
                        <td><WatchButton symbol={row.symbol} watchlist={watchlist} toggle={toggle} /></td>
                      </tr>
                      {match && open === row.symbol && <tr className="why"><td colSpan={columns.length + 3}><Why match={match} /></td></tr>}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
        {pages > 1 && (
          <div className="pager">
            <button className="btn small" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
            <span>Page {page + 1} of {pages}</span>
            <button className="btn small" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</button>
          </div>
        )}
        <p className="muted">
          Stocks to study, not signals to buy or sell. The table covers US stocks above $1 with an average volume of 250,000 shares or more.
          Week, month, quarter and daily range are known for the {table.candles.toLocaleString('en-US')} stocks whose charts the scan read, and a filter on an unknown value hides the stock.
        </p>
      </Section>
    </>
  )
}

function Head({ id, title, order, setSort }: { id: string; title: string; order: string; setSort: (sort: string) => void }) {
  const on = order.replace('-', '') === id
  const down = order.startsWith('-')
  return (
    <th aria-sort={on ? (down ? 'descending' : 'ascending') : undefined}>
      <button className="sort" aria-pressed={on} onClick={() => setSort(on ? (down ? id : `-${id}`) : id === 'symbol' || id === 'sector' ? id : `-${id}`)}>{title}{on && (down ? ' ▾' : ' ▴')}</button>
    </th>
  )
}

function Pick({ filter, names, value, change }: { filter: Filter; names: [string, string][]; value: Value | undefined; change: (value: Value | null) => void }) {
  const range = Array.isArray(value) ? value : null
  const known = range ? filter.ranges?.findIndex(([, item]) => item[0] === range[0] && item[1] === range[1]) ?? -1 : -1
  const [custom, setCustom] = useState(false)
  const typing = filter.ranges != null && (custom || (range != null && known < 0))
  const chosen = typing ? 'custom' : range ? String(known) : value === true ? 'yes' : typeof value === 'string' ? value : ''
  const limit = (side: 0 | 1, text: string) => {
    const next: Range = range ? [...range] : [null, null]
    next[side] = text.trim() === '' || !Number.isFinite(Number(text)) ? null : Number(text) * (filter.scale ?? 1)
    change(next[0] == null && next[1] == null ? null : next)
  }
  return (
    <div className={`pick ${value === undefined ? '' : 'on'}`}>
      <label>
        <span>{filter.label}</span>
        <select value={chosen} onChange={(event) => {
          const picked = event.target.value
          setCustom(picked === 'custom')
          if (picked === 'custom') return
          change(!picked ? null : picked === 'yes' ? true : filter.ranges ? filter.ranges[Number(picked)][1] : picked)
        }}>
          <option value="">Any</option>
          {filter.yes && <option value="yes">{filter.yes}</option>}
          {names.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          {filter.ranges?.map(([name], index) => <option key={name} value={index}>{name}</option>)}
          {filter.ranges && <option value="custom">Custom…</option>}
        </select>
      </label>
      {typing && (
        <div className="limits">
          {([0, 1] as const).map((side) => (
            <input
              key={side} type="number" step="any" placeholder={side ? 'Most' : 'Least'} aria-label={`${filter.label}, ${side ? 'most' : 'least'}`}
              defaultValue={range?.[side] == null ? '' : range[side] / (filter.scale ?? 1)} onChange={(event) => limit(side, event.target.value)}
            />
          ))}
          <small>{filter.unit}</small>
        </div>
      )}
    </div>
  )
}
