export interface SymbolMatch {
  symbol: string
  name: string
  exchange: string
}

export interface Candle {
  date: string
  open: number | null
  high: number | null
  low: number | null
  close: number | null
  volume: number | null
}

export interface Metric {
  label: string
  value: string | number | null
  note?: string | null
  source?: string | null
}

export interface AnalysisSection {
  id: string
  title: string
  items: Metric[]
}

export interface StockReport {
  symbol: string
  name: string
  exchange: string | null
  sector: string | null
  industry: string | null
  market_cap: number | null
  market_cap_class: string | null
  float_shares: number | null
  short_percent_float: number | null
  price: number | null
  change_percent: number | null
  volume: number | null
  average_volume_3m: number | null
  relative_volume: number | null
  year_range_ratio: number | null
  year_high: number | null
  year_low: number | null
  sma50: number | null
  sma200: number | null
  trend: string | null
  atr14: number | null
  support_20d: number | null
  resistance_20d: number | null
  pivot_levels: {
    pivot: number | null
    r1: number | null
    r2: number | null
    s1: number | null
    s2: number | null
  }
  indicator_settings: {
    moving_average_periods: number[]
    trend_short_period: number
    trend_long_period: number
    atr_period: number
    support_resistance_period: number
    average_volume_period: number
    chart_history_period: number
  }
  trailing_pe: number | null
  forward_pe: number | null
  target_mean_price: number | null
  history: Candle[]
  weekly_history: Candle[]
  warnings: string[]
  analysis_sections: AnalysisSection[]
  match_reasons?: string[]
}

export interface ScreenerFilters {
  price_mode: 'any' | 'below' | 'above'
  price_threshold: number
  market_cap_bucket: string
  min_average_volume: number | ''
  min_short_percent: number | ''
  max_float_shares: number | ''
  min_year_range_ratio: number | ''
  trend: string
}
