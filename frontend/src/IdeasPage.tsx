import { useState } from 'react'
import { compact, day, money, percent, share, times, tone } from './lib'
import { recentSymbols } from './saved'
import type { Criteria, IdeaMatch, Ideas, IdeaScreen } from './types'
import { Empty, Failed, href, Loading, Section, Spark, SymbolSearch, WatchButton, type Go } from './ui'

export interface Shared {
  ideas: Ideas | null
  ideasError: string
  reloadIdeas: () => void
  criteria: Criteria | null
  watchlist: string[]
  toggle: (symbol: string) => void
  go: Go
}

export function ScanStatus({ ideas }: { ideas: Ideas }) {
  const { scan, summary, session } = ideas
  const volume = summary?.median_relative_volume
  return (
    <div className="scan-status">
      {scan.running && (
        <div className="scan-progress" role="status">
          <span>{scan.step ?? 'Working'}… {session ? 'You see the last finished scan until then.' : 'The first scan takes several minutes.'}</span>
          <progress max={100} value={scan.progress} aria-label="Scan progress" />
        </div>
      )}
      {scan.error && !scan.running && <p className="error" role="alert">{scan.error}</p>}
      {summary && session && (
        <p className="muted center">
          Close of {day(session)} · {summary.stocks_checked.toLocaleString('en-US')} US stocks checked · {summary.candles_read.toLocaleString('en-US')} charts read
          {summary.details_missing > 0 && ` · Float and short interest are missing for ${summary.details_missing} stocks`}
          {volume != null && volume < 0.7 && ` · Quiet session: the middle stock traded ${times(volume)} its usual volume, so few stocks pass the volume rules`}
        </p>
      )}
    </div>
  )
}

export function IdeasPage({ ideas, ideasError, reloadIdeas, watchlist, toggle, go }: Shared) {
  const [chosen, setChosen] = useState<string | null>(null)
  const recent = recentSymbols()
  const screens = ideas?.screens ?? []
  const screen = screens.find((item) => item.id === chosen) ?? screens.find((item) => item.matches.length) ?? screens[0]
  const groups = [...new Set(screens.map((item) => item.group))]

  return (
    <div className="page home">
      <h1 className="main-title">Find Your Next Swing Idea</h1>
      <p className="lead">After every close, 14 course screens check the US market and build your lists. Type a symbol to see its full course table.</p>
      <SymbolSearch onSelect={(symbol) => go('analyze', symbol)} />
      <div className="chips">
        <span>{recent.length ? 'Recent' : 'Try'}</span>
        {(recent.length ? recent : ['NVDA', 'PLTR', 'MU', 'TSLA', 'AMZN', 'CAT']).map((symbol) => <a key={symbol} href={href('analyze', symbol)}>{symbol}</a>)}
      </div>

      {ideasError && <Failed message={ideasError} retry={reloadIdeas} />}
      {!ideas && !ideasError && <Loading text="Reading the daily lists" note="About a minute more if the server was asleep." />}
      {ideas && <ScanStatus ideas={ideas} />}
      {ideas && groups.map((group) => (
        <div key={group}>
          <h2 className="group">{group}</h2>
          <div className="grid four screens">
            {screens.filter((item) => item.group === group).map((item) => (
              <button
                key={item.id} className="card hover" aria-pressed={item.id === screen?.id}
                onClick={() => { setChosen(item.id); document.getElementById('matches-table')?.scrollIntoView({ behavior: 'smooth' }) }}
              >
                <span className="screen-count">{item.count}</span>
                <h3>{item.title}</h3>
                <p>{item.summary}</p>
              </button>
            ))}
          </div>
        </div>
      ))}
      {screen && ideas?.session && <ScreenResults key={screen.id} screen={screen} watchlist={watchlist} toggle={toggle} />}
    </div>
  )
}

function ScreenResults({ screen, watchlist, toggle }: { screen: IdeaScreen; watchlist: string[]; toggle: (symbol: string) => void }) {
  return (
    <Section id="matches-table" title={screen.title} intro={screen.rule}>
      <p className="muted">
        {screen.lesson} of the course. Sorted by course factors met.
        {screen.count > screen.matches.length && ` Showing the first ${screen.matches.length} of ${screen.count}.`}
        {screen.finviz_url && <> <a href={screen.finviz_url} target="_blank" rel="noreferrer">Open a Similar Screen in Finviz</a></>}
      </p>
      {screen.matches.length ? <IdeaTable matches={screen.matches} watchlist={watchlist} toggle={toggle} /> : (
        <Empty title="No stock passed today" message="That is normal. The course prefers no trade over a weak one." />
      )}
      <p className="muted">A match is an idea to study, not a signal to buy or sell.</p>
    </Section>
  )
}

export function IdeaTable({ matches, watchlist, toggle, labels }: { matches: IdeaMatch[]; watchlist: string[]; toggle: (symbol: string) => void; labels?: Map<string, string[]> }) {
  const [open, setOpen] = useState<string | null>(null)
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr><th>Stock</th><th>60 Sessions</th><th>Price</th><th>Day</th><th>Month</th><th>Volume</th><th>From High</th><th>Short</th><th>Float</th><th>{labels ? 'Lists' : 'Factors'}</th><th><span className="hidden">Actions</span></th></tr>
        </thead>
        <tbody>
          {matches.map((match) => [
            <tr key={match.symbol}>
              <th scope="row">
                <a href={href('analyze', match.symbol)}>{match.symbol}</a> {match.is_new && <span className="tag">New</span>}
                <span className="what">{match.name}</span>
              </th>
              <td><Spark values={match.spark} /></td>
              <td>{money(match.price)}</td>
              <td className={tone(match.change_percent)}>{percent(match.change_percent, 1)}</td>
              <td className={tone(match.month_percent)}>{percent(match.month_percent, 1)}</td>
              <td>{times(match.relative_volume)}</td>
              <td>{match.below_high_percent == null ? 'N/A' : `−${match.below_high_percent.toFixed(1)}%`}</td>
              <td>{share(match.short_percent_float)}</td>
              <td>{compact(match.float_shares)}</td>
              <td className={labels ? 'wrap' : ''}>
                {labels ? labels.get(match.symbol)?.join(', ') : (
                  <button className="sort" aria-expanded={open === match.symbol} onClick={() => setOpen(open === match.symbol ? null : match.symbol)}>
                    {match.score} of {match.factors.length} {open === match.symbol ? '▴' : '▾'}
                  </button>
                )}
              </td>
              <td><WatchButton symbol={match.symbol} watchlist={watchlist} toggle={toggle} /></td>
            </tr>,
            open === match.symbol && (
              <tr key={`${match.symbol}-why`} className="why"><td colSpan={11}><Why match={match} /></td></tr>
            ),
          ])}
        </tbody>
      </table>
    </div>
  )
}

function Why({ match }: { match: IdeaMatch }) {
  return (
    <div className="why-box">
      <strong>{match.headline}</strong>
      <p className="muted">
        {match.signal_date}{match.level != null && ` · Key price ${money(match.level)}`} · {match.industry ?? match.sector} · {match.identity} stock
        {match.next_earnings && ` · Reports ${match.next_earnings}`}{match.sessions_on_list > 1 && ` · ${match.sessions_on_list} sessions on this list`}
      </p>
      <Factors factors={match.factors} />
      {match.cautions.map((text) => <p className="caution" key={text}>⚠ {text}</p>)}
    </div>
  )
}

export function Factors({ factors }: { factors: IdeaMatch['factors'] }) {
  return (
    <ul className="checks">
      {factors.map((factor) => (
        <li key={factor.label}>
          <span className={`mark ${factor.met == null ? 'none' : factor.met ? 'yes' : 'no'}`} role="img" aria-label={factor.met == null ? 'Unknown' : factor.met ? 'Yes' : 'No'}>
            {factor.met == null ? '?' : factor.met ? '✓' : '✕'}
          </span>
          <span>{factor.label}</span>
        </li>
      ))}
    </ul>
  )
}
