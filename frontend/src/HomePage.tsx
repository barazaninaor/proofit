import { ScanStatus, type Shared } from './IdeaTable'
import { money, percent, times, tone } from './lib'
import { recentSymbols } from './saved'
import type { PickGroup } from './types'
import { Empty, Failed, href, link, Loading, Spark, SymbolSearch, WatchButton } from './ui'

/** The momentum presets of the Screener, as a short way in. */
const WAYS: [string, string][] = [
  ['gap-up-volume', 'Gap Up on Volume'], ['gap-at-high', 'Gap to a New High'], ['volume-up', 'Unusual Volume'],
  ['high-on-volume', 'New High on Volume'], ['low-float-volume', 'Low Float on Volume'], ['shorts-on-volume', 'Heavily Shorted on Volume'],
]

export function HomePage({ ideas, ideasError, reloadIdeas, criteria, watchlist, toggle, go }: Shared) {
  const recent = recentSymbols()
  const groups = ideas?.picks.filter((group) => group.picks.length) ?? []
  return (
    <div className="page home">
      <h1 className="main-title">Stocks to Study Today</h1>
      <p className="lead">The stocks with the most course reasons at once, taken from the screens after every close.</p>
      <SymbolSearch onSelect={(symbol) => go('analyze', symbol)} />
      {recent.length > 0 && <div className="chips"><span>Recent</span>{recent.map((symbol) => <a key={symbol} href={href('analyze', symbol)}>{symbol}</a>)}</div>}

      {ideasError && <Failed message={ideasError} retry={reloadIdeas} />}
      {!ideas && !ideasError && <Loading text="Reading the daily lists" note="About a minute more if the server was asleep." />}
      {ideas && <ScanStatus ideas={ideas} />}
      {ideas?.session && !groups.length && <Empty title="No stock passed today" message="That is normal. The course prefers no trade over a weak one." />}
      {groups.map((group) => <Picks key={group.id} group={group} noEntryDays={criteria?.no_entry_before_report_days} session={ideas?.session ?? ''} watchlist={watchlist} toggle={toggle} />)}

      <h2 className="group">Momentum Screens</h2>
      <div className="chips start">{WAYS.map(([id, title]) => <a key={id} href={link('screener', { preset: id })}>{title}</a>)}<a href={href('screener')}>All Filters</a></div>
      <p className="muted">These are stocks to study, not signals to buy or sell. Stocks that passed more screens come first, then those that met more course factors. That order is not a chance of success.</p>
    </div>
  )
}

function Picks({ group, noEntryDays, session, watchlist, toggle }: { group: PickGroup; noEntryDays?: number; session: string } & Pick<Shared, 'watchlist' | 'toggle'>) {
  return (
    <section>
      <h2 className="group">{group.title}</h2>
      <p className="muted">{group.text}</p>
      <div className="grid three picks">
        {group.picks.map(({ match, screen, lists }) => {
          const days = match.next_earnings ? Math.round((Date.parse(match.next_earnings) - Date.parse(session)) / 86_400_000) : null
          return (
            <article className="card" key={match.symbol}>
              <header>
                <div><h3><a href={href('analyze', match.symbol)}>{match.symbol}</a></h3><span className="what">{match.name}</span></div>
                <div className="pick-price"><strong>{money(match.price)}</strong><span className={tone(match.change_percent)}>{percent(match.change_percent, 1)}</span></div>
              </header>
              <Spark values={match.spark} />
              <p>{match.headline}.</p>
              <dl className="parts-row">
                <div><dt>Volume</dt><dd>{times(match.relative_volume)}</dd></div>
                <div><dt>Key Price</dt><dd>{money(match.level)}</dd></div>
                <div><dt>Factors</dt><dd title={`Factors of the ${screen} screen`}>{match.score} of {match.factors.length}</dd></div>
              </dl>
              <p className="muted">{lists.join(' · ')}</p>
              {days != null && noEntryDays != null && days >= 0 && days <= noEntryDays && <p className="caution">⚠ Reports in {days} {days === 1 ? 'day' : 'days'}</p>}
              <footer><a className="btn small" href={href('analyze', match.symbol)}>Open Course Table</a><WatchButton symbol={match.symbol} watchlist={watchlist} toggle={toggle} /></footer>
            </article>
          )
        })}
      </div>
    </section>
  )
}
