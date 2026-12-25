import { useState } from 'react'
import { compact, day, money, percent, share, times, tone } from './lib'
import type { Criteria, IdeaMatch, Ideas } from './types'
import { href, Spark, WatchButton, type Go } from './ui'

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

export function Why({ match }: { match: IdeaMatch }) {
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
