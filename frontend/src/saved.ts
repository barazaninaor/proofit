import { useSyncExternalStore } from 'react'
import { endSession, isRecord, isStringList, request } from './lib'

/** What the user saved, as it is in the database. A page changes it at once and the server gets it a moment later. */
export type Items = Readonly<Record<string, unknown>>
export interface SavedState { items: Items | null; error: string; unsaved: boolean }

const SAVE_DELAY = 600, RETRY_DELAY = 8000
let state: SavedState = { items: null, error: '', unsaved: false }
let username = ''
let waiting: Record<string, unknown> = {} // changed here, not yet confirmed by the server
let sending: Promise<void> | null = null
let timer: ReturnType<typeof setTimeout> | undefined
let changes = 0
const listeners = new Set<() => void>()

function set(next: Partial<SavedState>) {
  state = { ...state, ...next, unsaved: Object.keys(waiting).length > 0 }
  listeners.forEach((listener) => listener())
}
const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener) } }
export const useSaved = () => useSyncExternalStore(subscribe, () => state)
export const readSaved = (name: string): unknown => state.items?.[name]

/** Saves one item. Null deletes it. */
export function save(name: string, value: unknown) {
  if (JSON.stringify(state.items?.[name] ?? null) === JSON.stringify(value)) return
  changes += 1
  waiting = { ...waiting, [name]: value }
  set({ items: { ...state.items, [name]: value } })
  clearTimeout(timer)
  timer = setTimeout(flush, SAVE_DELAY)
}

/** Sends the waiting changes. It never throws: a failure stays on screen and is tried again. */
export async function flush(): Promise<void> {
  clearTimeout(timer)
  while (sending) await sending
  const batch = waiting
  if (!Object.keys(batch).length) return
  sending = request('/api/user-data', { method: 'POST', body: JSON.stringify({ items: batch }), keepalive: JSON.stringify(batch).length < 30_000 })
    .then(() => {
      changes += 1
      // An item that changed again while it was sent still waits.
      waiting = Object.fromEntries(Object.entries(waiting).filter(([name, value]) => batch[name] !== value))
      set({ error: '' })
    })
    .catch((error: Error) => {
      set({ error: error.message })
      timer = setTimeout(flush, RETRY_DELAY)
    })
    .finally(() => { sending = null })
  await sending
}

export async function loadSaved(): Promise<void> {
  const before = changes
  try {
    const found = await request<{ username: string; items: Items }>('/api/user-data')
    if (username && username !== found.username) waiting = {} // Another user logged in on this page.
    else if (before !== changes && state.items) return // This answer is older than the last change.
    username = found.username
    const moved = moveFromBrowser(found.items)
    waiting = { ...moved, ...waiting }
    set({ items: { ...found.items, ...waiting }, error: '' })
    if (Object.keys(waiting).length) await flush()
    if (Object.keys(moved).length && !state.unsaved) forgetBrowserCopy()
  } catch (error) {
    if (!state.items) set({ error: (error as Error).message })
  }
}

export async function leave() {
  await flush()
  if (state.unsaved) return // The notice says that the last change is not saved.
  username = ''
  endSession()
  set({ items: null, error: '' })
}

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') void flush()
  else if (state.items && !state.unsaved) void loadSaved() // Another device may have changed something.
})
window.addEventListener('beforeunload', (event) => {
  if (!state.unsaved) return
  void flush()
  event.preventDefault()
})

/* Earlier versions saved in the browser. Move that once, and never replace what the database has. */
const OLD = { watchlist: 'swing-matrix-watchlist', recent: 'proofit-recent', portfolio: 'proofit-portfolio-size', plans: 'proofit-plans', estimates: 'proofit-prospect-estimates' }
const BACKUP = 'proofit-not-moved'

function readOld(key: string): unknown {
  try {
    return JSON.parse(localStorage.getItem(key) ?? 'null')
  } catch {
    return null
  }
}

function browserItems(): Record<string, unknown> {
  const items: Record<string, unknown> = {}
  const watchlist = readOld(OLD.watchlist), recent = readOld(OLD.recent), portfolio = readOld(OLD.portfolio)
  if (isStringList(watchlist)) items.watchlist = watchlist
  if (isStringList(recent)) items.recent = recent
  if (typeof portfolio === 'string') items['portfolio-size'] = portfolio
  for (const [kind, key] of [['plan', OLD.plans], ['estimate', OLD.estimates]]) {
    const values = readOld(key)
    if (isRecord(values)) for (const [symbol, value] of Object.entries(values)) if (/^[A-Z0-9.^=-]{1,20}$/.test(symbol)) items[`${kind}:${symbol}`] = value
  }
  return items
}

function moveFromBrowser(database: Items): Record<string, unknown> {
  const items = browserItems(), moved: Record<string, unknown> = {}, different: Record<string, unknown> = {}
  for (const [name, value] of Object.entries(items)) {
    const existing = database[name]
    if (existing === undefined) moved[name] = value
    else if (name === 'watchlist') {
      const all = [...new Set([...(existing as string[]), ...(value as string[])])]
      if (all.length > (existing as string[]).length) moved.watchlist = all
    } else if (name !== 'recent' && JSON.stringify(existing) !== JSON.stringify(value)) different[name] = value
  }
  if (Object.keys(different).length) localStorage.setItem(BACKUP, JSON.stringify(different))
  if (!Object.keys(moved).length) forgetBrowserCopy()
  return moved
}

const forgetBrowserCopy = () => Object.values(OLD).forEach((key) => localStorage.removeItem(key))

export const savedList = (name: string): string[] | null => (isStringList(readSaved(name)) ? (readSaved(name) as string[]) : null)
export const recentSymbols = () => savedList('recent') ?? []
export const remember = (symbol: string) => save('recent', [symbol, ...recentSymbols().filter((item) => item !== symbol)].slice(0, 6))
