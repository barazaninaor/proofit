import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { IdeasPage, type Shared } from './IdeasPage'
import { isLoggedIn, onLoginChange, request } from './lib'
import { Login } from './Login'
import { MoversPage } from './MoversPage'
import { ProspectPage } from './Prospect'
import { flush, loadSaved, save, savedList, useSaved } from './saved'
import { StockPage } from './StockPage'
import type { Criteria, Ideas } from './types'
import { Failed, Footer, href, Loading, NavBar, type Page } from './ui'
import { WatchlistsPage } from './WatchlistsPage'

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
  const [{ page, symbol }, setRoute] = useState(readRoute)
  const [firstList, setFirstList] = useState<string[] | null>(null)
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
