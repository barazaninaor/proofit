import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { percent, request, titleCase } from './lib'
import type { ProspectReport } from './types'
import { Empty, Loading, SymbolSearch } from './ui'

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
    <div className="table-wrap">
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
              <th colSpan={years.length + 1}>{titleCase(row.label)}</th>
            </tr>
          ) : (
            <tr key={`${row.label}-${index}`}>
              <th scope="row">{titleCase(row.label)}</th>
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

export function ProspectPage({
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
    <div className="page prospect">
      <h1 className="main-title">Value the Business</h1>
      <p className="lead">Business quality, margins, statements, and a price with a margin of safety.</p>

      <SymbolSearch label="Load" onSelect={onSelectSymbol} />

      <p className="muted center disclaimer">
        Informational valuation aid only—not investment advice or a buy/sell recommendation.
      </p>
      {error && <div className="error" role="alert">{error}</div>}
      {loading && <Loading text="Reading ten years of statements" />}
      {report?.warnings.map((warning) => (
        <div className="muted" key={warning}>{warning}</div>
      ))}
      {!initialSymbol && !loading && (
        <Empty
          title="Search for a Company"
          message="Choose a ticker above to load its Prospect valuation and statements."
        />
      )}
      {report && (
        <>
          <section className="card section">
            <div className="prospect-company-heading">
              <div>
                <span className="section-kicker">{report.ticker.identifier}</span>
                <h2>{report.ticker.name}</h2>
              </div>
              <span className={`prospect-status prospect-status-${report.status}`}>
                {statusLabels[report.status] ?? report.status.replaceAll('_', ' ')}
              </span>
            </div>
            <div className="stats">
              <div><span>Latest Price</span><strong>{prospectPrice(report.price, report.price_currency)}</strong></div>
              <div><span>Sticker Price</span><strong>{prospectPrice(report.sticker, report.currency)}</strong></div>
              <div><span>MOS Price</span><strong>{prospectPrice(report.mos_price, report.currency)}</strong></div>
              <div><span>Historical Window</span><strong>{report.basis}</strong></div>
              <div><span>Complete Annual Points</span><strong>{report.points}</strong></div>
            </div>
            {report.flags.length > 0 && (
              <div className="prospect-flags">
                {report.flags.map((flag) => (
                  <span key={flag}>{flagLabels[flag] ?? flag.replaceAll('_', ' ')}</span>
                ))}
              </div>
            )}
            {report.reason && <p className="muted">Sticker Price unavailable: {report.reason.replaceAll('_', ' ')}.</p>}
          </section>

          <section className="card section">
            <div className="panel-heading">
              <div><h2>Sticker Price Calculation</h2></div>
            </div>
            <form className="prospect-growth-form" onSubmit={applyGrowthEstimate}>
              <label htmlFor="prospect-growth-input">Analyst Long-Term EPS Growth (%)</label>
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
                <button className="btn" type="submit" disabled={loading || !initialSymbol}>
                  {growthInput.trim() ? 'Apply Estimate' : 'Clear Estimate'}
                </button>
              </div>
              <span className="muted">
                Without an estimate, historical BVPS growth is used. Values are saved in this browser only.
                {savedEstimate ? ` Saved ${savedEstimate.percent}% on ${savedEstimate.date}.` : ''}
              </span>
            </form>
            <div className="stats">
              <div><span>Current diluted EPS (TTM)</span><strong>{prospectPrice(report.inputs.eps_ttm, report.currency)}</strong></div>
              <div><span>Historical BVPS Growth</span><strong>{percent(report.inputs.g_hist == null ? null : report.inputs.g_hist * 100)}</strong></div>
              <div><span>Growth Used</span><strong>{percent(report.inputs.g == null ? null : report.inputs.g * 100)}</strong></div>
              <div><span>Historical P/E Cap</span><strong>{report.inputs.historical_pe == null ? 'N/A' : report.inputs.historical_pe.toFixed(2)}</strong></div>
              <div><span>Estimated P/E Used</span><strong>{report.inputs.pe == null ? 'N/A' : report.inputs.pe.toFixed(2)}</strong></div>
              <div><span>Minimum Return</span><strong>{percent(report.inputs.minimum_return * 100)}</strong></div>
              <div><span>Future EPS</span><strong>{prospectPrice(report.inputs.future_eps, report.currency)}</strong></div>
              <div><span>Future Stock Price</span><strong>{prospectPrice(report.inputs.future_price, report.currency)}</strong></div>
            </div>
          </section>

          <section className="card section">
            <div className="panel-heading">
              <div><h2>Big Five</h2></div>
              <span className={report.rule1_pass ? 'prospect-result-pass' : 'prospect-result-fail'}>
                {report.rule1_pass ? 'All required criteria pass' : 'One or more criteria do not pass'}
              </span>
            </div>
            <div className="table-wrap">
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
                      <th scope="row">{titleCase(row.label)}</th>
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
                    <th scope="row">Long-Term Debt / FCF</th>
                    <td colSpan={4}>
                      {report.debt.years_to_repay == null ? 'N/A' : `${report.debt.years_to_repay.toFixed(2)} years`}
                    </td>
                    <td>{report.debt.maximum_years} years</td>
                    <td>{report.debt.pass ? 'Pass' : 'Does not pass'}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="muted">
              Long-term debt is compared with free cash flow; an unavailable or non-positive FCF cannot pass this test.
            </p>
          </section>

          <section className="card section">
            <div className="panel-heading">
              <div><h2>Annual Analysis</h2></div>
            </div>
            <ProspectDataTable years={historyYears} rows={historyRows} currency={report.currency} />
          </section>

          <section className="card section">
            <div className="panel-heading">
              <div><h2>Margins and Growth</h2></div>
            </div>
            <ProspectDataTable years={historyYears} rows={marginRows} currency={report.currency} />
            <div className="table-wrap">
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
                      <th scope="row">{titleCase(key.replaceAll('_', ' '))}</th>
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

          <section className="card section">
            <div className="panel-heading">
              <div><h2>Statements</h2></div>
              <div className="toggle" role="group" aria-label="Financial statements">
                {([
                  ['income', 'Income'],
                  ['balance', 'Balance Sheet'],
                  ['cash_flow', 'Cash Flow'],
                ] as const).map(([key, label]) => (
                  <button
                    key={key}
                                        type="button"
                    aria-pressed={activeStatement === key}
                    onClick={() => setActiveStatement(key)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            {statement && (
              <>
                <p className="muted">{statement.units_note} Currency: {statement.currency ?? 'not available'}.</p>
                <ProspectDataTable
                  years={statement.periods}
                  rows={statement.rows}
                  currency={statement.currency}
                />
              </>
            )}
          </section>
          <p className="muted">
            Source: {report.source}. Annual values are aligned by fiscal year; trailing-twelve-month values are excluded from historical growth.
            Updated {new Date(report.as_of).toLocaleString()}.
          </p>
        </>
      )}
    </div>
  )
}
