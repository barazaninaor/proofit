import { useCallback, useEffect, useState } from 'react'
import type { Shared } from './IdeasPage'
import { day, money, percent, request, times, tone } from './lib'
import type { StockReport } from './types'
import { Empty, Failed, href, Loading, Section, Spark, Stat, WatchButton } from './ui'

interface Movers {
  as_of: string | null
  stocks: StockReport[]
  market_scan?: { universe_size: number; scanned_count: number; minimum_daily_move_percent: number; minimum_relative_volume: number }
}

export function MoversPage({ watchlist, toggle }: Shared) {
  const [data, setData] = useState<Movers | null>(null)
  const [error, setError] = useState('')
  const load = useCallback(() => {
    setError('')
    request<Movers>('/api/hot').then(setData).catch((e: Error) => setError(e.message))
  }, [])
  useEffect(load, [load])

  const scan = data?.market_scan
  const groups = [
    ['Rising', data?.stocks.filter((stock) => (stock.change_percent ?? 0) > 0) ?? []],
    ['Falling', data?.stocks.filter((stock) => (stock.change_percent ?? 0) < 0) ?? []],
  ] as const
  return (
    <div className="page">
      <h1 className="main-title">S&P 500 Movers</h1>
      <p className="lead">Large companies that moved sharply on the last completed session. Look for the reason before the chart.</p>
      {error && <Failed message={error} retry={load} />}
      {!data && !error && <Loading text="Reading the index" note="The first scan of the day takes up to a minute." />}
      {data && scan && (
        <div className="stats">
          <Stat label="Session" value={data.as_of ? day(data.as_of) : 'N/A'} />
          <Stat label="Stocks checked" value={`${scan.scanned_count} of ${scan.universe_size}`} />
          <Stat label="Move" value={`${scan.minimum_daily_move_percent}% or more`} />
          <Stat label="Volume" value={`Above ${scan.minimum_relative_volume}× average`} />
        </div>
      )}
      {data && groups.map(([title, stocks]) => (
        <Section key={title} title={title}>
          {stocks.length === 0 ? <Empty title="No stock passed" message="No company moved this much on rising volume." /> : (
            <div className="table-wrap">
              <table>
                <thead><tr><th>Stock</th><th>60 Sessions</th><th>Price</th><th>Day</th><th>Volume</th><th>Sector</th><th><span className="hidden">Actions</span></th></tr></thead>
                <tbody>
                  {stocks.map((stock) => (
                    <tr key={stock.symbol}>
                      <th scope="row"><a href={href('analyze', stock.symbol)}>{stock.symbol}</a><span className="what">{stock.name}</span></th>
                      <td><Spark values={stock.history.map((row) => row.close).filter((value) => value != null)} /></td>
                      <td>{money(stock.price)}</td>
                      <td className={tone(stock.change_percent)}>{percent(stock.change_percent)}</td>
                      <td>{times(stock.relative_volume)}</td>
                      <td>{stock.sector ?? 'N/A'}</td>
                      <td><WatchButton symbol={stock.symbol} watchlist={watchlist} toggle={toggle} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Section>
      ))}
    </div>
  )
}
