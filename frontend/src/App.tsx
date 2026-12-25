import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { HomePage } from './HomePage'
import type { Shared } from './IdeaTable'
import { KnowledgePage } from './KnowledgePage'
import { isLoggedIn, onLoginChange, request } from './lib'
import { Login } from './Login'
import { flush, loadSaved, save, savedList, useSaved } from './saved'
import { ScreenerPage } from './ScreenerPage'
import { StockPage } from './StockPage'
import type { Criteria, Ideas } from './types'
import { Failed, Footer, href, Loading, NavBar, type Page } from './ui'
import { WatchlistsPage } from './WatchlistsPage'

// Links from the earlier version of the site still open the right page.
const PAGES: Record<string, Page> = {
  home: 'home', screener: 'screener', watchlists: 'watchlists', knowledge: 'knowledge', analyze: 'analyze',
  ideas: 'home', prospect: 'analyze', movers: 'screener', hot: 'screener',
}
const TITLES: Record<Page, string> = { home: 'Home', screener: 'Screener', watchlists: 'Watchlists', knowledge: 'Knowledge', analyze: 'Analyze' }

interface Route { page: Page; symbol: string; query: string }

function readRoute(): Route {
  const [name = '', query = ''] = window.location.hash.slice(1).split('?', 2)
  const page = PAGES[name] ?? 'home'
  const symbol = new URLSearchParams(query).get('symbol')?.trim().toUpperCase() ?? ''
  return page === 'analyze' && !symbol ? { page: 'home', symbol, query } : { page, symbol, query }
}

export default function App() {
  const loggedIn = useSyncExternalStore(onLoginChange, isLoggedIn)
  useEffect(() => { if (!loggedIn) document.title = 'Log In | Proofit' }, [loggedIn])
  if (loggedIn) return <SavedSite />
  return (
    <>
      <NavBar />
      <main><Login /></main>
      <Footer />
    </>
  )
}

/** Waits for the saved lists and plans, so that no page shows or saves an empty one by mistake. */
function SavedSite() {
  const { items, error } = useSaved()
  useEffect(() => { void loadSaved() }, [])
  if (items) return <Site />
  return (
    <>
      <NavBar />
      <main><div className="page">
        {error ? <Failed message={error} retry={loadSaved} /> : <Loading text="Reading your lists and plans" note="About a minute more if the server was asleep." />}
      </div></main>
      <Footer />
    </>
  )
}

function Site() {
  const { items, error: saveError, unsaved } = useSaved()
  const [{ page, symbol, query }, setRoute] = useState(readRoute)
  const [visit, setVisit] = useState(0)
  const [firstList, setFirstList] = useState<string[] | null>(null)
  const [ideas, setIdeas] = useState<Ideas | null>(null)
  const [criteria, setCriteria] = useState<Criteria | null>(null)
  const [ideasError, setIdeasError] = useState('')

  useEffect(() => {
    const sync = () => { setRoute(readRoute()); setVisit((count) => count + 1); window.scrollTo(0, 0) }
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [])

  useEffect(() => { document.title = `${symbol || TITLES[page]} | Proofit` }, [page, symbol])

  // A new visitor starts with the list from the settings file.
  useEffect(() => {
    request<{ watchlist: string[]; criteria: Criteria }>('/api/rules')
      .then((rules) => { setCriteria(rules.criteria); setFirstList(rules.watchlist) })
      .catch(() => {}) // The ideas request reports a server problem.
  }, [])
  // eslint-disable-next-line react-hooks/exhaustive-deps -- savedList reads items
  const watchlist = useMemo(() => savedList('watchlist') ?? firstList, [items, firstList])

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
    const now = savedList('watchlist') ?? firstList
    if (now) save('watchlist', now.includes(name) ? now.filter((item) => item !== name) : [...now, name])
  }, [firstList])
  const go = useCallback((next: Page, name?: string) => { window.location.hash = href(next, name) }, [])
  const shared: Shared = { ideas, ideasError, reloadIdeas, criteria, watchlist: watchlist ?? [], toggle, go }

  return (
    <>
      <NavBar page={page} />
      <main>
        {saveError && unsaved && <p className="save-error" role="alert">Your last change is not saved yet: {saveError} <button className="btn small" onClick={flush}>Try Again</button></p>}
        {page === 'home' && <HomePage {...shared} />}
        {page === 'screener' && <ScreenerPage key={visit} query={query} {...shared} />}
        {page === 'watchlists' && <WatchlistsPage {...shared} />}
        {page === 'knowledge' && <KnowledgePage query={query} />}
        {page === 'analyze' && <StockPage key={symbol} symbol={symbol} {...shared} />}
      </main>
      <Footer />
    </>
  )
}
