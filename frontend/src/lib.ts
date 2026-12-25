const API_URL = import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:8000'

const TOKEN = 'proofit-token'
const LOGIN_EVENT = 'proofit-login'

export const isLoggedIn = () => Boolean(localStorage.getItem(TOKEN))

function saveToken(token: string | null) {
  if (token) localStorage.setItem(TOKEN, token)
  else localStorage.removeItem(TOKEN)
  window.dispatchEvent(new Event(LOGIN_EVENT))
}

/** Reports a login or logout, also one in another tab. */
export function onLoginChange(listener: () => void) {
  window.addEventListener(LOGIN_EVENT, listener)
  window.addEventListener('storage', listener)
  return () => { window.removeEventListener(LOGIN_EVENT, listener); window.removeEventListener('storage', listener) }
}

export async function logIn(username: string, password: string) {
  const { token } = await request<{ token: string }>('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) })
  saveToken(token)
}

export function logOut() {
  request('/auth/logout', { method: 'POST' }).catch(() => {}) // The token also expires on the server.
  saveToken(null)
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  if (import.meta.env.VITE_STATIC_PREVIEW === 'true') {
    throw new Error('This preview has no data server.')
  }
  const token = localStorage.getItem(TOKEN)
  let response: Response
  try {
    response = await fetch(`${API_URL}${path}`, { ...init, headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}), ...init?.headers } })
  } catch (error) {
    if ((error as Error).name === 'AbortError') throw error
    throw new Error('The data server did not answer. It may be waking up, so try again in a minute.', { cause: error })
  }
  if (!response.ok) {
    if (response.status === 401 && token && token === localStorage.getItem(TOKEN)) saveToken(null)
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null
    throw new Error(typeof body?.detail === 'string' ? body.detail : `Server error (${response.status})`)
  }
  return (await response.json()) as T
}

const isNumber = (value: number | null | undefined): value is number => value != null && Number.isFinite(value)

export function money(value: number | null | undefined, digits = 2): string {
  return isNumber(value)
    ? new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: digits }).format(value)
    : 'N/A'
}

export function compact(value: number | null | undefined): string {
  return isNumber(value) ? new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 }).format(value) : 'N/A'
}

export function percent(value: number | null | undefined, digits = 2): string {
  return isNumber(value) ? `${value > 0 ? '+' : ''}${value.toFixed(digits)}%` : 'N/A'
}

export const share = (value: number | null | undefined) => (isNumber(value) ? `${value.toFixed(1)}%` : 'N/A')
export const times = (value: number | null | undefined) => (isNumber(value) ? `${value.toFixed(2)}×` : 'N/A')
export const tone = (value: number | null | undefined) => (!isNumber(value) || value === 0 ? '' : value > 0 ? 'up' : 'down')

export const day = (date: string) =>
  new Date(`${date}T00:00:00Z`).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })

const SMALL = new Set('a an the and or but nor of to in on at by for from with as per vs into over than it its any is are if'.split(' '))

/** Title case for headings, labels and buttons. Words that already have a capital stay as they are. */
export function titleCase(text: string): string {
  let start = true
  return text.split(/(\s+)/).map((word) => {
    if (!word.trim()) return word
    const first = start
    start = /[:?.]$/.test(word)
    return word.split('-').map((part, index) => {
      if (/[A-Z]/.test(part)) return part
      if (SMALL.has(part.replace(/[^a-z']/g, '')) && !(first && index === 0)) return part
      return part.replace(/^([^a-z0-9]*)([a-z])/, (_, before: string, letter: string) => before + letter.toUpperCase())
    }).join('-')
  }).join('')
}

export function readStored<T>(key: string, fallback: T, valid: (value: unknown) => boolean): T {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(key) ?? 'null')
    return valid(value) ? (value as T) : fallback
  } catch {
    return fallback
  }
}

/** Returns false when the browser refuses to save, for example in private mode. */
export function store(key: string, value: unknown): boolean {
  try {
    localStorage.setItem(key, JSON.stringify(value))
    return true
  } catch {
    return false
  }
}

export const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
export const isStringList = (value: unknown) => Array.isArray(value) && value.every((item) => typeof item === 'string')

const RECENT = 'proofit-recent'
export const recentSymbols = () => readStored<string[]>(RECENT, [], isStringList)
export const remember = (symbol: string) => store(RECENT, [symbol, ...recentSymbols().filter((item) => item !== symbol)].slice(0, 6))
