import { useCallback, useEffect, useState, useSyncExternalStore } from 'react'
import { IdeasPage, type Shared } from './IdeasPage'
import { isLoggedIn, isStringList, onLoginChange, readStored, request, store } from './lib'
import { Login } from './Login'
import { MoversPage } from './MoversPage'
import { ProspectPage } from './Prospect'
import { StockPage } from './StockPage'
import type { Criteria, Ideas } from './types'
import { Footer, href, NavBar, type Page } from './ui'
import { WatchlistsPage } from './WatchlistsPage'

const WATCHLIST = 'swing-matrix-watchlist'
// Links from the earlier version of the site still open the right page.
const PAGES: Record<string, Page> = {
  ideas: 'ideas', watchlists: 'watchlists', movers: 'movers', analyze: 'analyze', prospect: 'prospect', hot: 'movers', screener: 'watchlists',
}
const TITLES: Record<Page, string> = { ideas: 'Ideas', watchlists: 'Watchlists', movers: 'Movers', analyze: 'Analyze', prospect: 'Prospect' }

function readRoute(): { page: Page; symbol: string } {
  const [name = '', query = ''] = window.location.hash.slice(1).split('?', 2)
  const page = PAGES[name] ?? 'ideas'
  const symbol = new URLSearchParams(query).get('symbol')?.trim().toUpperCase() ?? ''
  return page === 'analyze' && !symbol ? { page: 'ideas', symbol } : { page, symbol }
}

export default function App() {
  const loggedIn = useSyncExternalStore(onLoginChange, isLoggedIn)
  useEffect(() => { if (!loggedIn) document.title = 'Log In | Proofit' }, [loggedIn])
  if (loggedIn) return <Site />
  return (
    <>
      <NavBar />
      <main><Login /></main>
      <Footer />
    </>
  )
}

function Site() {
  const [{ page, symbol }, setRoute] = useState(readRoute)
  const [watchlist, setWatchlist] = useState<string[] | null>(() => readStored<string[] | null>(WATCHLIST, null, isStringList))
  const [ideas, setIdeas] = useState<Ideas | null>(null)
  const [criteria, setCriteria] = useState<Criteria | null>(null)
  const [ideasError, setIdeasError] = useState('')

  useEffect(() => {
    const sync = () => { setRoute(readRoute()); window.scrollTo(0, 0) }
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [])

  useEffect(() => { document.title = `${symbol || TITLES[page]} | Proofit` }, [page, symbol])

  // A new visitor starts with the list from the settings file.
  useEffect(() => {
    request<{ watchlist: string[]; criteria: Criteria }>('/api/rules')
      .then((rules) => { setCriteria(rules.criteria); setWatchlist((now) => now ?? rules.watchlist) })
      .catch(() => {}) // The ideas request reports a server problem.
  }, [])
  useEffect(() => { if (watchlist) store(WATCHLIST, watchlist) }, [watchlist])

  const reloadIdeas = useCallback(() => {
    setIdeasError('')
    request<Ideas>('/api/ideas').then(setIdeas).catch((error: Error) => setIdeasError(error.message))
  }, [])
  useEffect(reloadIdeas, [reloadIdeas])

  const running = ideas?.scan.running ?? false
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => {
      request<Ideas['scan']>('/api/ideas/status')
        .then((scan) => { if (scan.running) setIdeas((now) => now && { ...now, scan }); else reloadIdeas() })
        .catch(() => {}) // The next check tries again.
    }, 5000)
    return () => clearInterval(timer)
  }, [running, reloadIdeas])

  const toggle = useCallback((name: string) => {
    setWatchlist((now) => (now ?? []).includes(name) ? (now ?? []).filter((item) => item !== name) : [...(now ?? []), name])
  }, [])
  const go = useCallback((next: Page, name?: string) => { window.location.hash = href(next, name) }, [])
  const shared: Shared = { ideas, ideasError, reloadIdeas, criteria, watchlist: watchlist ?? [], toggle, go }

  return (
    <>
      <NavBar page={page} />
      <main>
        {page === 'ideas' && <IdeasPage {...shared} />}
        {page === 'watchlists' && <WatchlistsPage {...shared} />}
        {page === 'movers' && <MoversPage {...shared} />}
        {page === 'analyze' && <StockPage key={symbol} symbol={symbol} {...shared} />}
        {page === 'prospect' && <ProspectPage initialSymbol={symbol} onSelectSymbol={(name) => go('prospect', name)} />}
      </main>
      <Footer />
    </>
  )
}
