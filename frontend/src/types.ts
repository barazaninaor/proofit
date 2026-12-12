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
    fibonacci_retracement_levels: number[]
  }
  trailing_pe: number | null
  forward_pe: number | null
  target_mean_price: number | null
  market_correlation: number | null
  sector_correlation: number | null
  revenue_growth_yoy: number | null
  earnings_growth_yoy: number | null
  average_earnings_reaction: number | null
  maximum_portfolio_allocation_percent: number | null
  history: Candle[]
  weekly_history: Candle[]
  warnings: string[]
  analysis_sections: AnalysisSection[]
  match_reasons?: string[]
}

export interface ProspectGrowth {
  long: number | null
  g5: number | null
  g3: number | null
  g1: number | null
  pass?: boolean | null
}

export interface ProspectReport {
  ticker: {
    symbol: string
    name: string
    exchange: string
    identifier: string
  }
  source: string
  as_of: string
  price: number | null
  currency: string | null
  price_currency: string | null
  points: number
  big_five_threshold: number
  basis: '10Y' | '5Y' | 'insufficient'
  window_periods: number | null
  flags: string[]
  warnings: string[]
  inputs: {
    eps_ttm: number | null
    g_hist: number | null
    g_analyst: number | null
    g_analyst_source: string | null
    g_analyst_date: string | null
    g: number | null
    historical_pe: number | null
    default_pe: number | null
    pe: number | null
    minimum_return: number
    future_eps: number | null
    future_price: number | null
  }
  sticker: number | null
  mos_price: number | null
  status: string
  reason: string | null
  rule1_pass: boolean
  big_five: {
    roic: {
      avg_long: number | null
      avg_5: number | null
      avg_1: number | null
      pass: boolean | null
    }
    equity: ProspectGrowth
    eps: ProspectGrowth
    sales: ProspectGrowth
    fcf: ProspectGrowth
  }
  debt: {
    long_term_debt: number
    free_cash_flow: number | null
    years_to_repay: number | null
    maximum_years: number
    pass: boolean
    flags: string[]
  }
  history: {
    year: number
    bvps: number | null
    equity: number | null
    eps: number | null
    revenue: number | null
    fcf: number | null
    roic: number | null
    average_pe: number | null
    long_term_debt: number | null
    shares: number | null
    gross_profit: number | null
    operating_profit: number | null
    net_income: number | null
    currency: string | null
    growth: {
      bvps: number | null
      eps: number | null
      revenue: number | null
      fcf: number | null
    }
    debt_years_to_repay: number | null
  }[]
  margins: {
    annual: {
      year: number
      revenue: number | null
      gross_profit: number | null
      operating_profit: number | null
      net_income: number | null
      gross_margin: number | null
      operating_margin: number | null
      profit_margin: number | null
    }[]
    growth: Record<string, ProspectGrowth>
  }
  statements: Record<
    'income' | 'balance' | 'cash_flow',
    {
      periods: number[]
      rows: {
        label: string
        type: 'heading' | 'number' | 'per_share'
        values: Record<string, number | null>
      }[]
      currency: string | null
      units_note: string
    }
  >
}
