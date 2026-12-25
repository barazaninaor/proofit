import { useState } from 'react'
import { isRecord, money, readStored, store } from './lib'
import type { CourseCard } from './types'
import { Section } from './ui'

const PLANS = 'proofit-plans'
const PORTFOLIO = 'proofit-portfolio-size'

export interface Plan {
  entryPrice: string
  stop: string
  target: string
  percent: string
  horizon: string
  goals: string
  entry: string
  adjustments: string
  notes: string
}
const EMPTY: Plan = { entryPrice: '', stop: '', target: '', percent: '', horizon: '', goals: '', entry: '', adjustments: '', notes: '' }

export function readPlan(symbol: string): Plan {
  const saved = readStored<Record<string, unknown>>(PLANS, {}, isRecord)[symbol]
  if (!isRecord(saved)) return EMPTY
  return Object.fromEntries(Object.keys(EMPTY).map((key) => [key, typeof saved[key] === 'string' ? saved[key] : ''])) as unknown as Plan
}

const HORIZONS = ['Days', 'Weeks', 'Months', 'Longer']

export function TradePlan({ symbol, card, plan, setPlan }: { symbol: string; card: CourseCard; plan: Plan; setPlan: (plan: Plan) => void }) {
  const [portfolio, setPortfolio] = useState(() => readStored<string>(PORTFOLIO, '10000', (value) => typeof value === 'string'))
  const [saved, setSaved] = useState(true)
  const change = (key: keyof Plan, value: string) => {
    const next = { ...plan, [key]: value }
    setPlan(next)
    setSaved(store(PLANS, { ...readStored<Record<string, unknown>>(PLANS, {}, isRecord), [symbol]: next }))
  }
  const start = card.plan
  const { percent: limit, minimum_risk_reward, minimum_target_percent } = card.position_limit
  // Empty fields use the levels from the chart.
  const number = (text: string, fallback: number | null | undefined) => (text.trim() === '' ? fallback ?? NaN : Number(text))
  const entry = number(plan.entryPrice, start?.entry), stop = number(plan.stop, start?.stop), target = number(plan.target, start?.target)
  const size = number(plan.percent, limit), money_ = Number(portfolio)
  const valid = entry > 0 && stop > 0 && stop < entry && size > 0 && money_ > 0
  const shares = valid ? Math.floor((money_ * size) / 100 / entry) : 0
  const loss = shares * (entry - stop), gain = shares * (target - entry)
  const ratio = valid && target > entry ? (target - entry) / (entry - stop) : null
  const reward = target > entry ? (target / entry - 1) * 100 : null
  const checks: [string, boolean | null][] = [
    [`Reward is ${minimum_risk_reward}× the risk or more`, ratio == null ? null : ratio >= minimum_risk_reward],
    [`Target is ${minimum_target_percent}% away or more`, reward == null ? null : reward >= minimum_target_percent],
    [`Position is within the ${limit}% ceiling`, size > 0 ? size <= limit : null],
    ['Horizon, goals and entry are written down', Boolean(plan.horizon && plan.goals.trim() && plan.entry.trim())],
  ]
  const field = (key: 'entryPrice' | 'stop' | 'target' | 'percent', label: string, hint: string, fallback: number | null | undefined, unit = '$') => (
    <label>{label}
      <span className="input"><input type="number" min="0" step="any" inputMode="decimal" value={plan[key]} placeholder={fallback == null ? '' : String(fallback)} onChange={(event) => change(key, event.target.value)} />{unit}</span>
      <small>{hint}</small>
    </label>
  )
  const text = (key: 'goals' | 'entry' | 'adjustments' | 'notes', label: string, hint: string) => (
    <label className="notes-box">{label}<textarea rows={2} value={plan[key]} placeholder={hint} onChange={(event) => change(key, event.target.value)} /></label>
  )
  return (
    <Section id="plan" title="Trade plan" intro="Decide the exit before the entry. Empty prices use levels from the chart, as a starting point only.">
      <div className="editor">
        <div>
          <div className="editor-fields">
            <label>Portfolio Size
              <span className="input"><input type="number" min="0" step="any" inputMode="decimal" value={portfolio} onChange={(event) => { setPortfolio(event.target.value); setSaved(store(PORTFOLIO, event.target.value)) }} />$</span>
              <small>Used for every stock</small>
            </label>
            {field('percent', 'Part of the Portfolio', `Course ceiling: ${limit}%`, limit, '%')}
            {field('entryPrice', 'Entry', 'Last close', start?.entry)}
            {field('stop', 'Stop', start ? `Below ${start.stop_from}` : 'No level found', start?.stop)}
            {field('target', 'Target', start?.target_from ?? 'No level found', start?.target)}
          </div>
          <h4>Horizon</h4>
          <div className="toggle" role="group" aria-label="Horizon">
            {HORIZONS.map((name) => <button key={name} aria-pressed={plan.horizon === name} onClick={() => change('horizon', plan.horizon === name ? '' : name)}>{name}</button>)}
          </div>
          {text('entry', 'Entry Strategy', 'What must happen first? For example: a weekly close above resistance on high volume.')}
          {text('goals', 'Goals', 'Price and return. One exit, or several steps?')}
          {text('adjustments', 'Needed Adjustments', 'What do you already hold in this sector?')}
          {text('notes', 'Notes', 'Why this stock? Two or three main reasons.')}
        </div>
        <div className="editor-result" aria-live="polite">
          <span className="stat-label">Reward for Each $1 of Risk</span>
          <strong className={ratio != null && ratio < minimum_risk_reward ? 'down' : ''}>{ratio == null ? 'N/A' : `$${ratio.toFixed(2)}`}</strong>
          {valid ? (
            <>
              <span>{shares.toLocaleString('en-US')} shares, {money(shares * entry)}</span>
              <span className="down">At the stop: −{money(loss)} ({((loss / money_) * 100).toFixed(1)}% of the portfolio)</span>
              {ratio != null && <span className="up">At the target: +{money(gain)} (+{reward?.toFixed(1)}%)</span>}
            </>
          ) : <span>Enter a stop below the entry.</span>}
          <ul className="checks">
            {checks.map(([label, met]) => <li key={label}><span className={`mark ${met == null ? 'none' : met ? 'yes' : 'no'}`} role="img" aria-label={met == null ? 'Unknown' : met ? 'Yes' : 'No'}>{met == null ? '?' : met ? '✓' : '✕'}</span><span>{label}</span></li>)}
          </ul>
        </div>
      </div>
      <p className="muted">{saved ? 'Saved in this browser only.' : 'This browser did not allow saving, so the plan will be lost when you leave.'} A gap can pass the stop, so the real loss can be larger.</p>
    </Section>
  )
}
