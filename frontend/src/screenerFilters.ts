/** The filters of the Screener page. A filter is [least, most], a yes, or a chosen name. */
export interface Row {
  symbol: string; name: string; sector: string; exchange: string | null; industry: string | null; price: number
  change: number | null; gap: number | null; gap_open: boolean | null; from_open: number | null; close_position: number | null
  volume: number | null; average_volume: number | null; relative_volume: number | null; market_cap: number | null
  float_shares: number | null; shares_outstanding: number | null; short_percent: number | null; short_at_least: number | null; growing: boolean | null
  below_high: number | null; above_low: number | null; new_high: boolean | null; new_low: boolean | null; year_range: number | null
  from_sma50: number | null; from_sma200: number | null; trend: string | null
  week: number | null; month: number | null; quarter: number | null; daily_range: number | null
  days_listed: number | null; days_to_report: number | null; setups: [string, number][]
}
export type Range = [number | null, number | null]
export type Value = Range | boolean | string
export type Filters = Record<string, Value>

export interface Filter {
  id: string
  label: string
  group: 'Descriptive' | 'Volume and Gaps' | 'Chart' | 'Shares'
  /** Choices of a range filter. A filter without them offers names or yes. */
  ranges?: [string, Range][]
  names?: [string, string][]
  yes?: string
  unit?: string
  /** What one typed unit is worth, for example a million shares. */
  scale?: number
}

const over = (value: number, text = `Over ${value}%`): [string, Range] => [text, [value, null]]
const under = (value: number, text = `Under ${value}%`): [string, Range] => [text, [null, value]]
const M = 1e6, B = 1e9

export const FILTERS: Filter[] = [
  { id: 'setup', label: 'Course Setup', group: 'Descriptive', names: [] },
  { id: 'sector', label: 'Sector', group: 'Descriptive', names: [] },
  { id: 'exchange', label: 'Exchange', group: 'Descriptive', names: [] },
  { id: 'market_cap', label: 'Market Cap', group: 'Descriptive', unit: '$M', scale: M, ranges: [
    ['Mega (over $100B)', [100 * B, null]], ['Large ($10B to $100B)', [10 * B, 100 * B]], ['Medium ($2B to $10B)', [2 * B, 10 * B]],
    ['Small ($250M to $2B)', [250 * M, 2 * B]], ['Tiny (under $250M)', [null, 250 * M]], ['Over $2B', [2 * B, null]], ['Under $2B', [null, 2 * B]],
  ] },
  { id: 'price', label: 'Price', group: 'Descriptive', unit: '$', ranges: [['Under $10', [null, 10]], ['Over $10', [10, null]], ['Under $5', [null, 5]], ['$10 to $50', [10, 50]], ['Over $50', [50, null]]] },
  { id: 'days_listed', label: 'IPO Date', group: 'Descriptive', unit: 'days ago', ranges: [['In the last month', [0, 31]], ['In the last 180 days', [0, 180]], ['In the last year', [0, 365]], ['More than a year ago', [366, null]]] },
  { id: 'days_to_report', label: 'Earnings Date', group: 'Descriptive', unit: 'days', ranges: [['Within 7 days', [0, 7]], ['Within 14 days', [0, 14]], ['More than 14 days away', [15, null]]] },
  { id: 'growing', label: 'Revenue Growth', group: 'Descriptive', yes: '20% a year or more' },

  { id: 'relative_volume', label: 'Relative Volume', group: 'Volume and Gaps', unit: '×', ranges: [1, 1.5, 2, 3, 5, 10].map((n) => over(n, `Over ${n}×`)).concat([under(0.7, 'Under 0.7×')]) },
  { id: 'average_volume', label: 'Average Volume', group: 'Volume and Gaps', unit: 'K shares', scale: 1000, ranges: [over(5e5, 'Over 500K'), over(M, 'Over 1M'), over(2 * M, 'Over 2M'), over(1e7, 'Over 10M'), under(5e5, 'Under 500K')] },
  { id: 'volume', label: 'Volume Today', group: 'Volume and Gaps', unit: 'K shares', scale: 1000, ranges: [over(5e5, 'Over 500K'), over(M, 'Over 1M'), over(5 * M, 'Over 5M'), over(2e7, 'Over 20M')] },
  { id: 'gap', label: 'Gap', group: 'Volume and Gaps', unit: '%', ranges: [['Up 3% or more', [3, null]], ['Up 5% or more', [5, null]], ['Up 10% or more', [10, null]], ['Down 3% or more', [null, -3]], ['Down 5% or more', [null, -5]], ['Down 10% or more', [null, -10]]] },
  { id: 'gap_open', label: 'Gap Stayed Open', group: 'Volume and Gaps', yes: 'Did not close the gap' },
  { id: 'change', label: 'Change Today', group: 'Volume and Gaps', unit: '%', ranges: [['Up', [0.01, null]], ['Up 3% or more', [3, null]], ['Up 5% or more', [5, null]], ['Up 10% or more', [10, null]], ['Down', [null, -0.01]], ['Down 5% or more', [null, -5]], ['Less than 1% either way', [-1, 1]]] },
  { id: 'from_open', label: 'Change From Open', group: 'Volume and Gaps', unit: '%', ranges: [['Up', [0.01, null]], ['Up 3% or more', [3, null]], ['Down', [null, -0.01]], ['Down 3% or more', [null, -3]]] },
  { id: 'close_position', label: 'Close in the Day', group: 'Volume and Gaps', unit: '0 to 1', ranges: [['Top third', [0.67, null]], ['Upper half', [0.5, null]], ['Bottom third', [null, 0.33]]] },

  { id: 'trend', label: 'Trend', group: 'Chart', names: [['Rising', 'Rising'], ['Mixed', 'Mixed'], ['Falling', 'Falling']] },
  { id: 'below_high', label: 'Below 52-Week High', group: 'Chart', unit: '%', ranges: [['Within 3%', [null, 3]], ['Within 5%', [null, 5]], ['Within 10%', [null, 10]], over(20, 'More than 20%'), over(40, 'More than 40%'), ['About half (43% to 57%)', [43, 57]]] },
  { id: 'new_high', label: 'New 52-Week High', group: 'Chart', yes: 'Reached today' },
  { id: 'above_low', label: 'Above 52-Week Low', group: 'Chart', unit: '%', ranges: [['Within 5%', [null, 5]], ['Within 10%', [null, 10]], ['Within 35%', [null, 35]], over(100, 'Doubled or more')] },
  { id: 'new_low', label: 'New 52-Week Low', group: 'Chart', yes: 'Reached today' },
  { id: 'from_sma50', label: '50-Day Average', group: 'Chart', unit: '% from it', ranges: [['Price above', [0, null]], ['Price below', [null, 0]], ['Within 3%', [-3, 3]], over(20, '20% above or more')] },
  { id: 'from_sma200', label: '200-Day Average', group: 'Chart', unit: '% from it', ranges: [['Price above', [0, null]], ['Price below', [null, 0]], ['Within 3%', [-3, 3]], over(50, '50% above or more')] },
  { id: 'week', label: 'Week', group: 'Chart', unit: '%', ranges: [['Up', [0.01, null]], over(5, 'Up 5% or more'), over(10, 'Up 10% or more'), over(20, 'Up 20% or more'), ['Down', [null, -0.01]], ['Down 10% or more', [null, -10]]] },
  { id: 'month', label: 'Month', group: 'Chart', unit: '%', ranges: [['Up', [0.01, null]], over(10, 'Up 10% or more'), over(20, 'Up 20% or more'), over(50, 'Up 50% or more'), ['Down', [null, -0.01]], ['Down 20% or more', [null, -20]]] },
  { id: 'quarter', label: 'Quarter', group: 'Chart', unit: '%', ranges: [['Up', [0.01, null]], over(20, 'Up 20% or more'), over(50, 'Up 50% or more'), over(100, 'Doubled or more'), ['Down', [null, -0.01]], ['Down 30% or more', [null, -30]]] },
  { id: 'daily_range', label: 'Average Daily Range', group: 'Chart', unit: '%', ranges: [over(3), over(6), over(10), under(2)] },
  { id: 'year_range', label: 'Yearly Range', group: 'Chart', unit: '×', ranges: [over(2, 'High is twice the low or more'), over(3, 'Three times or more'), over(5, 'Five times or more')] },

  { id: 'float', label: 'Float', group: 'Shares', unit: 'M shares', scale: M, ranges: [under(10 * M, 'Under 10M (most risky)'), under(20 * M, 'Under 20M'), under(50 * M, 'Under 50M (unusual)'), under(100 * M, 'Under 100M')] },
  { id: 'short', label: 'Short Interest', group: 'Shares', unit: '% of float', ranges: [over(10, 'Over 10%'), over(15, 'Over 15%'), over(20, 'Over 20% (preferred)'), over(30, 'Over 30%')] },
]
const KNOWN = new Set([...FILTERS.map((filter) => filter.id), 'setup_day'])

const within = (value: number | null, [least, most]: Range) => value != null && (least == null || value >= least) && (most == null || value <= most)

export function passes(row: Row, filters: Filters): boolean {
  return Object.entries(filters).every(([id, wanted]) => {
    // A setup and its day belong together: both must be true for the same signal.
    if (id === 'setup_day') return true
    if (id === 'setup') return row.setups.some(([name, age]) => name === wanted && (!Array.isArray(filters.setup_day) || within(age, filters.setup_day)))
    if (id === 'float' && Array.isArray(wanted)) {
      // The float is never larger than all shares, so a small company passes even when its float is unknown.
      return within(row.float_shares ?? (wanted[0] == null ? row.shares_outstanding : null), wanted)
    }
    if (id === 'short' && Array.isArray(wanted)) return within(row.short_percent ?? (wanted[1] == null ? row.short_at_least : null), wanted)
    const value = row[id as keyof Row]
    return Array.isArray(wanted) ? within(value as number | null, wanted) : value === wanted
  })
}

/** Reads filters from a link and drops anything this version does not know. */
export function readFilters(text: string | null): Filters {
  try {
    const found = JSON.parse(text ?? '{}') as Filters
    const limit = (value: unknown) => value === null || typeof value === 'number'
    return Object.fromEntries(Object.entries(found).filter(([id, value]) => KNOWN.has(id) && (
      typeof value === 'string' || value === true || (Array.isArray(value) && value.length === 2 && value.every(limit)))))
  } catch {
    return {}
  }
}

export function describe(filter: Filter, value: Value, names: [string, string][]): string {
  if (!Array.isArray(value)) return typeof value === 'string' ? names.find(([id]) => id === value)?.[1] ?? value : filter.yes ?? 'Yes'
  const known = filter.ranges?.find(([, range]) => range[0] === value[0] && range[1] === value[1])
  if (known) return known[0]
  const [least, most] = value.map((limit) => limit == null ? null : Number((limit / (filter.scale ?? 1)).toFixed(4)))
  const text = least == null ? `${most} or less` : most == null ? `${least} or more` : `${least} to ${most}`
  return `${text} ${filter.unit ?? ''}`.trim()
}
