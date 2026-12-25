import { useEffect, useMemo, useState } from 'react'
import { Factors, type Shared } from './IdeasPage'
import { compact, money, percent, request, share, times, titleCase, tone } from './lib'
import { remember, useSaved } from './saved'
import { PriceChart, type ChartLevel } from './PriceChart'
import { readPlan, TradePlan, type Plan } from './TradePlan'
import type { CourseCard, CourseRow, StockReport } from './types'
import { Failed, href, Loading, Section, Stat, SymbolSearch, WatchButton } from './ui'

const NAV = [['overview', 'Overview'], ['charts', 'Charts'], ['table', 'Course Table'], ['plan', 'Trade Plan'], ['competitors', 'Competitors'], ['ai', 'AI Analysis']]

export function StockPage({ symbol, watchlist, toggle, go }: Shared & { symbol: string }) {
  const [report, setReport] = useState<StockReport | null>(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const control = new AbortController()
    request<StockReport>(`/api/stocks/${encodeURIComponent(symbol)}`, { signal: control.signal })
      .then((found) => { setReport(found); remember(found.symbol) })
      .catch((e: Error) => { if (e.name !== 'AbortError') setError(e.message) })
    return () => control.abort()
  }, [symbol, attempt])

  const search = <SymbolSearch onSelect={(name) => go('analyze', name)} />
  if (error) {
    return (
      <div className="page narrow center">
        <h1 className="main-title">{symbol}</h1>
        <Failed message={error} retry={() => { setError(''); setAttempt(attempt + 1) }} />
        {search}
      </div>
    )
  }
  if (!report?.course_card) return <Loading text={`Analyzing ${symbol}`} note="The first look at a stock takes 5 to 20 seconds, or about a minute more if the server was asleep." />
  return (
    <div className="page">
      {search}
      <View report={report} card={report.course_card} watchlist={watchlist} toggle={toggle} />
    </div>
  )
}

function View({ report, card, watchlist, toggle }: { report: StockReport; card: CourseCard; watchlist: string[]; toggle: (symbol: string) => void }) {
  const plan = readPlan(useSaved().items, report.symbol)
  const levels = useMemo<ChartLevel[]>(() => [
    ...card.levels.support.slice(0, 2).map((level) => ({ price: level.price, label: 'Support', color: '#22c55e' })),
    ...card.levels.resistance.slice(0, 2).map((level) => ({ price: level.price, label: 'Resistance', color: '#ef4444' })),
  ], [card])
  const reward = card.plan?.risk_reward
  const pivots = report.pivot_levels
  return (
    <>
      <header className="stock-head">
        <div>
          <h1>{report.name !== report.symbol && `${report.name} `}<span className="ticker">{report.symbol}</span></h1>
          <p className="muted">{[report.sector, report.industry, report.market_cap_class].filter(Boolean).join(' · ')}</p>
          <WatchButton symbol={report.symbol} watchlist={watchlist} toggle={toggle} />
        </div>
        <div className="head-price">
          <strong>{money(report.price)}</strong> <span className={tone(report.change_percent)}>{percent(report.change_percent)}</span>
          <small>Close of {card.as_of}</small>
        </div>
      </header>
      <nav className="subnav" aria-label="Sections">
        {NAV.map(([id, name]) => <a key={id} href={`#${id}`} onClick={(event) => { event.preventDefault(); document.getElementById(id)?.scrollIntoView({ behavior: 'smooth' }) }}>{name}</a>)}
        <a href={href('prospect', report.symbol)}>Prospect</a>
      </nav>
      {report.warnings.length > 0 && <ul className="notes card">{report.warnings.map((text) => <li key={text}>{text}</li>)}</ul>}

      <Section id="overview" title="Does it fit the course">
        <div className={`answer ${card.setups.length ? 'yes' : 'maybe'}`}>
          <strong>{card.setups.length ? card.setups.map((setup) => setup.title).join(' · ') : 'No Course Setup Right Now'}</strong>
          <p>{card.setups.length ? `${card.setups[0].headline}.` : 'Nothing in the last completed candles matches a technique from the lessons.'}</p>
        </div>
        <div className="stats">
          <Stat label="Stock identity" value={card.identity.level} note={`${card.identity.score} of ${card.identity.known} risk signs`} />
          <Stat label="Type" value={card.classification.type ?? 'N/A'} note={card.classification.reasons.join(', ')} />
          <Stat label="Largest position" value={`${card.position_limit.percent}%`} note="Course ceiling for one stock" />
          <Stat label="Reward for each $1 of risk" value={reward == null ? 'N/A' : `$${reward.toFixed(2)}`} note="From chart levels" tone={reward != null && reward < 1 ? 'down' : ''} />
        </div>
        <div className="grid two">
          <Points title="What supports it" items={card.supports} good />
          <Points title="What works against it" items={card.against} />
        </div>
        {card.setups.map((setup) => (
          <details key={setup.id}>
            <summary>{setup.title}: {setup.score} of {setup.factors.length} Factors <small>{setup.lesson}</small></summary>
            <p>{setup.headline}.</p>
            <Factors factors={setup.factors} />
            {setup.cautions.map((text) => <p className="caution" key={text}>⚠ {text}</p>)}
          </details>
        ))}
        <p className="muted">Fixed course rules on completed candles. An analysis tool, not investment advice.</p>
      </Section>

      <Section id="charts" title="Charts" intro="Look for ideas on the weekly chart and choose the time on the daily chart.">
        <div className="legend"><span><i style={{ background: '#00d2ff' }} />SMA 50</span><span><i style={{ background: '#fbb315' }} />SMA 200</span><span><i style={{ background: '#8b949e' }} />Average volume</span></div>
        <div className="charts">
          <div><h3>Weekly</h3><PriceChart candles={report.weekly_history} timeframe="week" indicatorSettings={report.indicator_settings} levels={levels} /></div>
          <div><h3>Daily</h3><PriceChart candles={report.history} timeframe="day" indicatorSettings={report.indicator_settings} levels={levels} /></div>
        </div>
        <h3>Pivot Levels for the Next Session</h3>
        <div className="stats">
          {([['S2', pivots.s2], ['S1', pivots.s1], ['Pivot', pivots.pivot], ['R1', pivots.r1], ['R2', pivots.r2]] as const).map(([name, value]) => <Stat key={name} label={name} value={money(value)} />)}
        </div>
      </Section>

      <Section id="table" title="Course table" intro={`${card.filled} of ${card.total} rows are filled from data. ${card.yours} are yours to decide.`}>
        {card.sections.map((section) => (
          <div key={section.id}>
            <h3>{section.title}</h3>
            <div className="table-wrap">
              <table className="course">
                <thead><tr><th>Criterion</th><th>Value</th><th>Details</th></tr></thead>
                <tbody>{section.rows.map((row) => <Row key={row.label} row={row} plan={plan} />)}</tbody>
              </table>
            </div>
          </div>
        ))}
        <p className="muted"><span className="mark yes">✓</span> supports the course rule <span className="mark watch-mark">!</span> needs attention. No mark means information only.</p>
      </Section>

      <TradePlan symbol={report.symbol} card={card} plan={plan} />
      <Competitors symbol={report.symbol} own={report} />
      <Research symbol={report.symbol} />
    </>
  )
}

const Points = ({ title, items, good = false }: { title: string; items: string[]; good?: boolean }) => (
  <div>
    <h3>{titleCase(title)}</h3>
    {items.length ? (
      <ul className="points">
        {items.map((text) => <li key={text}><span className={`mark ${good ? 'yes' : 'no'}`} aria-hidden="true">{good ? '+' : '−'}</span><span>{text}</span></li>)}
      </ul>
    ) : <p className="muted">Nothing stands out in the data.</p>}
  </div>
)

function Row({ row, plan }: { row: CourseRow; plan: Plan }) {
  const own = row.plan_key ? plan[row.plan_key] : ''
  return (
    <tr className={`row-${row.status}`}>
      <th scope="row">
        {row.status === 'good' && <span className="mark yes" role="img" aria-label="Supports">✓</span>}
        {row.status === 'watch' && <span className="mark watch-mark" role="img" aria-label="Needs attention">!</span>}
        {row.label}
      </th>
      <td>
        {row.status === 'user' ? own ? <strong>{row.plan_key === 'target' ? money(Number(own)) : own}</strong> : <a href="#plan" onClick={(event) => { event.preventDefault(); document.getElementById('plan')?.scrollIntoView({ behavior: 'smooth' }) }}>Fill in Your Plan</a>
          : row.parts?.length ? <>{row.value && row.value !== 'N/A' && <strong>{row.value}</strong>}<dl className="parts-row">{row.parts.map((part) => <div key={part.label}><dt>{part.label}</dt><dd className={part.tone ?? ''}>{part.value}</dd></div>)}</dl></>
            : row.symbols?.length ? <span className="symbols">{row.symbols.map((name) => <a key={name} href={href('analyze', name)}>{name}</a>)}</span>
              : <strong>{row.value}</strong>}
      </td>
      <td>
        {row.long && row.detail ? <details><summary>Read the Description</summary><p>{row.detail}</p></details> : row.detail}
        {row.financials && row.financials.length > 0 && <Financials items={row.financials} />}
        {row.gaps && row.gaps.length > 0 && <ul className="plain">{row.gaps.map((gap) => <li key={gap.date}>{gap.date}: <span className={tone(gap.size_percent)}>{percent(gap.size_percent, 1)}</span> {gap.type.toLowerCase()}, {gap.score} of {gap.score_of} factors, {gap.filled ? 'closed' : 'open'}</li>)}</ul>}
        {row.levels && row.levels.length > 0 && <span className="levels">{row.levels.map((level) => <span key={level.ratio}>{(level.ratio * 100).toFixed(1).replace('.0', '')}%: {money(level.price)}</span>)}</span>}
        {row.links && row.links.length > 0 && <ul className="plain">{row.links.map((link) => <li key={link.title}>{link.url ? <a href={link.url} target="_blank" rel="noreferrer">{link.title}</a> : link.title}</li>)}</ul>}
        {row.source && row.status !== 'missing' && <small className="source">{row.source}</small>}
      </td>
    </tr>
  )
}

const Financials = ({ items }: { items: NonNullable<CourseRow['financials']> }) => (
  <details>
    <summary>Years and Quarters</summary>
    <ul className="plain">
      {items.map((item) => <li key={`${item.kind}-${item.period}`}>{item.period}: revenue {compact(item.revenue)}, net income <span className={tone(item.net_income)}>{compact(item.net_income)}</span></li>)}
    </ul>
  </details>
)

function Competitors({ symbol, own }: { symbol: string; own: StockReport }) {
  const [stocks, setStocks] = useState<StockReport[] | null>(null)
  const [state, setState] = useState<'idle' | 'loading'>('idle')
  const [error, setError] = useState('')
  const load = () => {
    setState('loading'); setError('')
    request<{ stocks: StockReport[] }>(`/api/stocks/${encodeURIComponent(symbol)}/peers`)
      .then((found) => setStocks(found.stocks)).catch((e: Error) => setError(e.message)).finally(() => setState('idle'))
  }
  return (
    <Section id="competitors" title="Competitors" intro="Size and performance next to similar companies, chosen by Finviz.">
      {error && <Failed message={error} retry={load} />}
      {!stocks && !error && <button className="btn" onClick={load} disabled={state === 'loading'}>{state === 'loading' ? 'Loading…' : 'Compare With Competitors'}</button>}
      {stocks && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Stock</th><th>Market Cap</th><th>Price</th><th>Month</th><th>Quarter</th><th>Year</th><th>Trend</th><th>Forward P/E</th><th>Short</th><th>Range</th></tr></thead>
            <tbody>
              {[own, ...stocks].map((stock) => (
                <tr key={stock.symbol}>
                  <th scope="row"><a href={href('analyze', stock.symbol)}>{stock.symbol}</a><span className="what">{stock.name}</span></th>
                  <td>{money(stock.market_cap) === 'N/A' ? 'N/A' : `$${compact(stock.market_cap)}`}</td><td>{money(stock.price)}</td>
                  <td className={tone(stock.performance.month)}>{percent(stock.performance.month, 1)}</td>
                  <td className={tone(stock.performance.quarter)}>{percent(stock.performance.quarter, 1)}</td>
                  <td className={tone(stock.performance.year)}>{percent(stock.performance.year, 1)}</td>
                  <td>{stock.trend ?? 'N/A'}</td><td>{stock.forward_pe == null ? 'N/A' : stock.forward_pe.toFixed(1)}</td>
                  <td>{share(stock.short_percent_float)}</td><td>{times(stock.year_range_ratio)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  )
}

interface AIAnalysis {
  swot: Record<'strengths' | 'weaknesses' | 'opportunities' | 'threats', { point: string; evidence: string }[]>
  trade_plan: { check: string; status: 'met' | 'not_met' | 'unknown'; evidence: string }[]
  model_used: string
  generated_at: string
}

function Research({ symbol }: { symbol: string }) {
  const [analysis, setAnalysis] = useState<AIAnalysis | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const run = () => {
    setLoading(true); setError('')
    request<AIAnalysis>(`/api/stocks/${encodeURIComponent(symbol)}/ai-analysis`, { method: 'POST' })
      .then(setAnalysis).catch((e: Error) => setError(e.message)).finally(() => setLoading(false))
  }
  return (
    <Section id="ai" title="AI analysis" intro="SWOT and a course checklist, written by AI from the data on this page. It can be wrong.">
      {error && <Failed message={error} retry={run} />}
      {!analysis && !error && <button className="btn" onClick={run} disabled={loading}>{loading ? 'Writing the Analysis…' : 'Create AI Analysis'}</button>}
      {analysis && (
        <>
          <div className="swot">
            {(['strengths', 'weaknesses', 'opportunities', 'threats'] as const).map((part) => (
              <div key={part} className={part}>
                <h3>{titleCase(part)}</h3>
                {analysis.swot[part].length ? <ul>{analysis.swot[part].map((item) => <li key={item.point}><strong>{item.point}</strong> <span className="muted">{item.evidence}</span></li>)}</ul> : <p className="muted">Nothing could be shown from the data.</p>}
              </div>
            ))}
          </div>
          <h3>Course Checklist</h3>
          <ul className="checks">
            {analysis.trade_plan.map((item) => (
              <li key={item.check}>
                <span className={`mark ${item.status === 'met' ? 'yes' : item.status === 'not_met' ? 'no' : 'none'}`} role="img" aria-label={item.status.replace('_', ' ')}>{item.status === 'met' ? '✓' : item.status === 'not_met' ? '✕' : '?'}</span>
                <span>{item.check}</span><small>{item.evidence}</small>
              </li>
            ))}
          </ul>
          <p className="muted">Written {new Date(analysis.generated_at).toLocaleString('en-GB')} by {analysis.model_used}. Not a recommendation to buy or sell.</p>
        </>
      )}
    </Section>
  )
}
