import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react'
import { request, titleCase } from './lib'
import { leave } from './saved'
import type { SymbolMatch } from './types'

export type Go = (page: Page, symbol?: string) => void
export type Page = 'home' | 'screener' | 'watchlists' | 'knowledge' | 'analyze'

export const link = (page: Page, params: Record<string, string>) => `#${page}?${new URLSearchParams(params)}`
export const href = (page: Page, symbol?: string) => symbol ? link(page, { symbol }) : `#${page}`

const LINKS: [Page, string][] = [['home', 'Home'], ['screener', 'Screener'], ['watchlists', 'Watchlists'], ['knowledge', 'Knowledge']]

export function NavBar({ page }: { page?: Page }) {
  const [open, setOpen] = useState(false)
  const close = () => setOpen(false)
  return (
    <nav className="navbar" aria-label="Main">
      <a href={href('home')} className="brand" onClick={close}>
        <img src={`${import.meta.env.BASE_URL}icon.svg?v=2`} alt="" width={52} height={52} />
        <span>Proofit</span>
      </a>
      {page && <button className="nav-toggle" aria-label="Menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span /><span /><span />
      </button>}
      {page && <div className={`nav-links ${open ? 'open' : ''}`}>
        {LINKS.map(([id, name]) => (
          <a key={id} href={href(id)} className={page === id ? 'active' : ''} aria-current={page === id ? 'page' : undefined} onClick={close}>{name}</a>
        ))}
        <button onClick={leave}>Log Out</button>
      </div>}
    </nav>
  )
}

export const Footer = () => (
  <footer className="footer">
    <div>
      <strong>Proofit</strong>
      <span>An analysis tool, not investment advice. Data can be late or wrong. Completed candles only.</span>
    </div>
    <span>Created by <strong className="glow">Naor Barazani</strong></span>
  </footer>
)

export function SymbolSearch({ onSelect, label = 'Analyze', autoFocus = false }: { onSelect: (symbol: string) => void; label?: string; autoFocus?: boolean }) {
  const [text, setText] = useState('')
  const [matches, setMatches] = useState<SymbolMatch[]>([])
  const [active, setActive] = useState(-1)
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLFormElement>(null)

  useEffect(() => {
    const query = text.trim().toUpperCase()
    if (!query) return
    const control = new AbortController()
    const timer = setTimeout(() => {
      request<{ matches: SymbolMatch[] }>(`/api/symbols?q=${encodeURIComponent(query.slice(0, 12))}`, { signal: control.signal })
        .then((found) => { setMatches(found.matches.slice(0, 8)); setActive(-1) })
        .catch(() => {}) // Suggestions only help; the typed symbol still works.
    }, 200)
    return () => { clearTimeout(timer); control.abort() }
  }, [text])

  useEffect(() => {
    const outside = (event: MouseEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', outside)
    return () => document.removeEventListener('mousedown', outside)
  }, [])

  const choose = (symbol: string) => {
    const clean = symbol.trim().toUpperCase()
    if (!clean) return
    setText(''); setMatches([]); setOpen(false)
    onSelect(clean)
  }
  const shown = open && text.trim() !== '' && matches.length > 0

  return (
    <form
      ref={box} className="search" role="search"
      onSubmit={(event: FormEvent) => { event.preventDefault(); choose(active >= 0 ? matches[active].symbol : text) }}
    >
      <input
        value={text} autoFocus={autoFocus} placeholder="Stock symbol, for example PLTR" aria-label="Stock symbol" maxLength={12}
        role="combobox" aria-expanded={shown} aria-controls="matches" autoComplete="off" spellCheck={false}
        onFocus={() => setOpen(true)}
        onChange={(event) => { setText(event.target.value); setOpen(true) }}
        onKeyDown={(event: KeyboardEvent) => {
          if (event.key === 'Escape') setOpen(false)
          if (!shown || (event.key !== 'ArrowDown' && event.key !== 'ArrowUp')) return
          event.preventDefault()
          setActive(event.key === 'ArrowDown' ? (active + 1) % matches.length : (active <= 0 ? matches.length : active) - 1)
        }}
      />
      <button className="btn" type="submit">{label}</button>
      {shown && (
        <ul id="matches" role="listbox">
          {matches.map((match, index) => (
            <li key={match.symbol} role="option" aria-selected={index === active} onMouseDown={() => choose(match.symbol)}>
              <strong>{match.symbol}</strong><span>{match.name}</span><small>{match.exchange}</small>
            </li>
          ))}
        </ul>
      )}
    </form>
  )
}

export function Section({ id, title, intro, children }: { id?: string; title: string; intro?: ReactNode; children: ReactNode }) {
  return (
    <section id={id} className="card section">
      <header><h2>{titleCase(title)}</h2></header>
      {intro && <p className="intro">{intro}</p>}
      {children}
    </section>
  )
}

export const Stat = ({ label, value, note, tone = '' }: { label: string; value: ReactNode; note?: ReactNode; tone?: string }) => (
  <div className="stat">
    <span className="stat-label">{titleCase(label)}</span>
    <span className={`stat-value ${tone}`}>{value}</span>
    {note && <span className="stat-note">{note}</span>}
  </div>
)

export const Loading = ({ text, note }: { text: string; note?: string }) => (
  <div className="loading" role="status">
    <div className="spinner" />
    <h2>{titleCase(text)}</h2>
    {note && <small>{note}</small>}
  </div>
)

export const Empty = ({ title, message }: { title: string; message: string }) => (
  <div className="empty center"><h3>{titleCase(title)}</h3><p>{message}</p></div>
)

export const Failed = ({ message, retry }: { message: string; retry: () => void }) => (
  <div className="center"><p className="error" role="alert">{message}</p><p><button className="btn small" onClick={retry}>Try Again</button></p></div>
)

export function Spark({ values }: { values: number[] }) {
  if (values.length < 2) return null
  const min = Math.min(...values)
  const spread = Math.max(...values) - min || 1
  const points = values.map((value, index) => `${(index / (values.length - 1)) * 100},${29 - ((value - min) / spread) * 26}`).join(' ')
  return (
    <svg className="spark" viewBox="0 0 100 32" preserveAspectRatio="none" role="img" aria-label="Closing prices, last 60 sessions">
      <polyline points={points} fill="none" stroke={values[values.length - 1] >= values[0] ? 'var(--up)' : 'var(--down)'} strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

export function WatchButton({ symbol, watchlist, toggle }: { symbol: string; watchlist: string[]; toggle: (symbol: string) => void }) {
  const on = watchlist.includes(symbol)
  return (
    <button className="btn small" aria-pressed={on} aria-label={`${on ? 'Remove' : 'Add'} ${symbol} ${on ? 'from' : 'to'} my list`} onClick={() => toggle(symbol)}>
      {on ? '✓ Watching' : '+ Watch'}
    </button>
  )
}
