import { useEffect, useMemo, useRef, useState } from 'react'
import {
  CandlestickSeries, ColorType, createChart, HistogramSeries, LineSeries, LineStyle,
  type IChartApi, type IPriceLine, type ISeriesApi, type MouseEventParams, type Time,
} from 'lightweight-charts'
import { money } from './lib'
import type { StockReport } from './types'

export interface ChartLevel { price: number; label: string; color: string }

export function PriceChart({
  candles,
  timeframe,
  indicatorSettings,
  levels,
}: {
  candles: StockReport['history']
  timeframe: 'week' | 'day'
  indicatorSettings: StockReport['indicator_settings']
  levels: ChartLevel[]
}) {
  const containerRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const candleSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const [maxHistorySnapshot, setMaxHistorySnapshot] = useState<{
    candles: StockReport['history']
    timeframe: 'week' | 'day'
    indicatorSettings: StockReport['indicator_settings']
  } | null>(null)
  const fibLinesRef = useRef<IPriceLine[]>([])
  const manualLineLinesRef = useRef<IPriceLine[]>([])
  const drawingFibRef = useRef(false)
  const firstFibPriceRef = useRef<number | null>(null)
  const drawingLineRef = useRef(false)
  const [drawingFib, setDrawingFib] = useState(false)
  const [hasFirstFibPoint, setHasFirstFibPoint] = useState(false)
  const [hasFibLevels, setHasFibLevels] = useState(false)
  const [drawingLine, setDrawingLine] = useState(false)
  const [manualLineCount, setManualLineCount] = useState(0)
  const [toolStatus, setToolStatus] = useState('')
  const [showLevels, setShowLevels] = useState(true)
  const safeCandles = useMemo(
    () => candles.filter((item) => item.open != null && item.high != null && item.low != null && item.close != null),
    [candles],
  )
  const defaultVisibleRange = useMemo(() => {
    if (safeCandles.length < 2) return null
    const firstCandleDate = safeCandles[0].date
    const lastCandleDate = safeCandles[safeCandles.length - 1].date
    const startDate = new Date(`${lastCandleDate}T00:00:00.000Z`)
    startDate.setUTCFullYear(startDate.getUTCFullYear() - (timeframe === 'day' ? 1 : 2))
    const requestedStartDate = startDate.toISOString().slice(0, 10)
    const visibleStartDate = requestedStartDate < firstCandleDate ? firstCandleDate : requestedStartDate
    return {
      from: visibleStartDate as Time,
      to: lastCandleDate as Time,
    }
  }, [safeCandles, timeframe])
  const isShowingMaxHistory =
    maxHistorySnapshot?.candles === candles
    && maxHistorySnapshot.timeframe === timeframe
    && maxHistorySnapshot.indicatorSettings === indicatorSettings
  const atr = useMemo(() => {
    const ranges = safeCandles.flatMap((item, index) => {
      if (index === 0) return []
      const previousClose = safeCandles[index - 1].close as number
      return [Math.max(
        (item.high as number) - (item.low as number),
        Math.abs((item.high as number) - previousClose),
        Math.abs((item.low as number) - previousClose),
      )]
    })
    const recentRanges = ranges.slice(-indicatorSettings.atr_period)
    return recentRanges.length === indicatorSettings.atr_period
      ? recentRanges.reduce((total, range) => total + range, 0) / recentRanges.length
      : null
  }, [indicatorSettings.atr_period, safeCandles])
  const relativeVolume = useMemo(() => {
    const currentVolume = safeCandles[safeCandles.length - 1]?.volume
    const priorVolumes = safeCandles
      .slice(-(indicatorSettings.average_volume_period + 1), -1)
      .flatMap((item) => item.volume == null ? [] : [item.volume])
    if (currentVolume == null || priorVolumes.length !== indicatorSettings.average_volume_period) return null
    const average = priorVolumes.reduce((total, volume) => total + volume, 0) / priorVolumes.length
    return average > 0 ? currentVolume / average : null
  }, [indicatorSettings.average_volume_period, safeCandles])

  useEffect(() => {
    const element = containerRef.current
    if (!element || safeCandles.length === 0) return
    const chart = createChart(element, {
      width: element.clientWidth,
      height: element.clientHeight || 440,
      layout: { background: { type: ColorType.Solid, color: '#0d1117' }, textColor: '#94a3b8' },
      grid: { vertLines: { color: '#1a2029' }, horzLines: { color: '#1a2029' } },
      rightPriceScale: { borderColor: '#30363d', scaleMargins: { top: 0.08, bottom: 0.25 } },
      timeScale: { borderColor: '#30363d', timeVisible: false, minBarSpacing: 0.05 },
      handleScroll: {
        mouseWheel: false,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true },
      crosshair: { vertLine: { color: '#00a3cc' }, horzLine: { color: '#00a3cc' } },
    })
    chartRef.current = chart
    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: '#22c55e',
      downColor: '#ef4444',
      borderUpColor: '#22c55e',
      borderDownColor: '#ef4444',
      wickUpColor: '#22c55e',
      wickDownColor: '#ef4444',
    })
    candleSeriesRef.current = candleSeries
    candleSeries.setData(
      safeCandles.map((item) => ({
        time: item.date as Time,
        open: item.open as number,
        high: item.high as number,
        low: item.low as number,
        close: item.close as number,
      })),
    )
    const movingAverage = (period: number) => {
      let total = 0
      return safeCandles.flatMap((item, index) => {
        total += item.close as number
        if (index >= period) total -= safeCandles[index - period].close as number
        return index >= period - 1
          ? [{ time: item.date as Time, value: total / period }]
          : []
      })
    }
    const movingAverageColors = ['#00d2ff', '#fbb315', '#a78bfa']
    indicatorSettings.moving_average_periods.forEach((period, index) => {
      chart.addSeries(LineSeries, {
        color: movingAverageColors[index % movingAverageColors.length],
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: false,
      }).setData(movingAverage(period))
    })

    chart.addSeries(HistogramSeries, {
      priceScaleId: 'volume',
      priceFormat: { type: 'volume' },
      lastValueVisible: false,
      priceLineVisible: false,
    }).setData(
      safeCandles.flatMap((item) =>
        item.volume == null
          ? []
          : [{
              time: item.date as Time,
              value: item.volume,
              color: (item.close ?? 0) >= (item.open ?? 0) ? 'rgba(34, 197, 94, .45)' : 'rgba(239, 68, 68, .45)',
            }],
      ),
    )
    let totalVolume = 0
    const volumes = safeCandles.flatMap((item) => item.volume == null ? [] : [item])
    const volumeAverages = volumes.flatMap((item, index) => {
      totalVolume += item.volume as number
      if (index >= indicatorSettings.average_volume_period) {
        totalVolume -= volumes[index - indicatorSettings.average_volume_period].volume as number
      }
      return index >= indicatorSettings.average_volume_period - 1
        ? [{ time: item.date as Time, value: totalVolume / indicatorSettings.average_volume_period }]
        : []
    })
    chart.addSeries(LineSeries, {
      priceScaleId: 'volume',
      color: '#8b949e',
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: false,
    }).setData(volumeAverages)
    const handleChartClick = (param: MouseEventParams<Time>) => {
      if (!param.point) {
        if (drawingFibRef.current || drawingLineRef.current) {
          setToolStatus('Click inside the price area above the volume bars.')
        }
        return
      }
      const selectedPrice = candleSeries.coordinateToPrice(param.point.y)
      if (selectedPrice == null || !Number.isFinite(selectedPrice)) {
        setToolStatus('Click inside the price area above the volume bars.')
        return
      }
      if (drawingLineRef.current) {
        const labelIndex = manualLineLinesRef.current.length + 1
        const line = candleSeries.createPriceLine({
          price: selectedPrice,
          color: '#ffffff',
          lineWidth: 2,
          lineStyle: LineStyle.Solid,
          axisLabelVisible: true,
          title: `Line ${labelIndex}`,
        })
        manualLineLinesRef.current.push(line)
        setManualLineCount(manualLineLinesRef.current.length)
        setToolStatus(`Line ${labelIndex} added at ${money(selectedPrice)}. Click again to add another.`)
        return
      }
      if (!drawingFibRef.current) return
      if (firstFibPriceRef.current == null) {
        firstFibPriceRef.current = selectedPrice
        setHasFirstFibPoint(true)
        setToolStatus('First price selected. Click the second swing point.')
        return
      }

      const low = Math.min(firstFibPriceRef.current, selectedPrice)
      const high = Math.max(firstFibPriceRef.current, selectedPrice)
      const range = high - low
      if (range <= 0) {
        setToolStatus('Choose two different price levels.')
        return
      }

      fibLinesRef.current.forEach((line) => candleSeries.removePriceLine(line))
      const fibonacciColors = ['#94a3b8', '#14b8a6', '#22c55e', '#eab308', '#f97316', '#ef4444', '#94a3b8']
      fibLinesRef.current = indicatorSettings.fibonacci_retracement_levels.map((ratio, index) => {
        const label = `${Number((ratio * 100).toFixed(1))}%`
        return candleSeries.createPriceLine({
          price: high - range * ratio,
          color: fibonacciColors[index % fibonacciColors.length],
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: `Fib ${label}`,
        })
      })
      firstFibPriceRef.current = null
      setHasFirstFibPoint(false)
      drawingFibRef.current = false
      setDrawingFib(false)
      setHasFibLevels(fibLinesRef.current.length > 0)
      setToolStatus('Fibonacci retracement levels drawn.')
    }
    chart.subscribeClick(handleChartClick)
    chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } })
    if (defaultVisibleRange) {
      chart.timeScale().setVisibleRange(defaultVisibleRange)
    } else {
      chart.timeScale().fitContent()
    }
    const observer = new ResizeObserver((entries) => {
      const { width, height } = entries[0]?.contentRect ?? { width: 0, height: 0 }
      if (width && height) chart.applyOptions({ width, height })
    })
    observer.observe(element)
    return () => {
      chart.unsubscribeClick(handleChartClick)
      observer.disconnect()
      chartRef.current = null
      candleSeriesRef.current = null
      fibLinesRef.current = []
      manualLineLinesRef.current = []
      chart.remove()
    }
  }, [safeCandles, indicatorSettings, timeframe, defaultVisibleRange])

  useEffect(() => {
    const series = candleSeriesRef.current
    if (!series || !showLevels) return
    const lines = levels.map((level) => series.createPriceLine({
      price: level.price, color: level.color, lineWidth: 1, lineStyle: LineStyle.Dotted, axisLabelVisible: true, title: level.label,
    }))
    // The chart may already be gone, together with its lines.
    return () => { if (candleSeriesRef.current === series) lines.forEach((line) => series.removePriceLine(line)) }
  }, [levels, showLevels, safeCandles, indicatorSettings, timeframe, defaultVisibleRange])

  return (
    <div className="chart-content">
      <div className="chart-tool-controls">
        <button
          className="btn small"
          type="button"
          aria-pressed={isShowingMaxHistory}
          disabled={safeCandles.length === 0}
          onClick={() => {
            const timeScale = chartRef.current?.timeScale()
            if (!timeScale) return
            if (isShowingMaxHistory) {
              if (defaultVisibleRange) timeScale.setVisibleRange(defaultVisibleRange)
              else timeScale.fitContent()
              setMaxHistorySnapshot(null)
            } else {
              timeScale.fitContent()
              setMaxHistorySnapshot({ candles, timeframe, indicatorSettings })
            }
          }}
        >
          All History
        </button>
        <button className="btn small" type="button" aria-pressed={showLevels} onClick={() => setShowLevels(!showLevels)}>
          Levels
        </button>
        <button
          className="btn small"
          type="button"
          aria-pressed={drawingFib}
          disabled={safeCandles.length === 0}
          onClick={() => {
            drawingLineRef.current = false
            setDrawingLine(false)
            if (drawingFib) {
              drawingFibRef.current = false
              firstFibPriceRef.current = null
              setHasFirstFibPoint(false)
              setDrawingFib(false)
              setToolStatus('Fibonacci drawing cancelled.')
              return
            }
            drawingFibRef.current = true
            firstFibPriceRef.current = null
            setHasFirstFibPoint(false)
            setDrawingFib(true)
            setToolStatus('Click the first swing point on the price chart.')
          }}
        >
          {drawingFib ? 'Cancel Drawing' : 'Draw Fibonacci'}
        </button>
        <button
          className="btn small"
          type="button"
          aria-pressed={drawingLine}
          disabled={safeCandles.length === 0}
          onClick={() => {
            const nextMode = !drawingLine
            drawingLineRef.current = nextMode
            drawingFibRef.current = false
            firstFibPriceRef.current = null
            setDrawingLine(nextMode)
            setDrawingFib(false)
            setHasFirstFibPoint(false)
            setToolStatus(nextMode ? 'Click the chart to draw a horizontal line. Click Draw Line again to stop.' : 'Line drawing stopped.')
          }}
        >
          Draw Line
        </button>
        <button
          className="btn small"
          type="button"
          disabled={!hasFibLevels && manualLineCount === 0}
          onClick={() => {
            fibLinesRef.current.forEach((line) => candleSeriesRef.current?.removePriceLine(line))
            fibLinesRef.current = []
            manualLineLinesRef.current.forEach((line) => candleSeriesRef.current?.removePriceLine(line))
            manualLineLinesRef.current = []
            setHasFibLevels(false)
            setManualLineCount(0)
            setToolStatus('Manual lines cleared.')
          }}
        >
          Clear Drawings
        </button>
        <span className="chart-tool-status" aria-live="polite">
          {drawingFib && hasFirstFibPoint
            ? 'Click the second swing point.'
            : toolStatus}
        </span>
      </div>
      {safeCandles.length ? (
        <div className={`price-chart ${drawingFib || drawingLine ? 'drawing-fibonacci' : ''}`} ref={containerRef} />
      ) : (
        <div className="chart-empty">Not enough completed candles to display a chart.</div>
      )}
      <p className="chart-stats">
        {timeframe === 'day' ? 'Daily' : 'Weekly'} ATR-{indicatorSettings.atr_period}: {atr == null ? 'N/A' : money(atr)}
        {' · '}Relative volume: {relativeVolume == null ? 'N/A' : `${relativeVolume.toFixed(2)}×`}
        {' · '}Completed candles only
      </p>
    </div>
  )
}
