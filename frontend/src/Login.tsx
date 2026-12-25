import { useState, type FormEvent } from 'react'
import { logIn } from './lib'

export function Login() {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      await logIn(String(form.get('username')), String(form.get('password'))) // App then shows the requested page.
    } catch (reason) {
      setError((reason as Error).message)
      setBusy(false)
    }
  }
  return (
    <section className="page">
      <h1 className="main-title">Log In</h1>
      <form className="login card" onSubmit={submit}>
        <label>Email<input name="username" type="email" autoComplete="username" required /></label>
        <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
        {error && <p className="down" role="alert">{error}</p>}
        <button className="btn" disabled={busy}>{busy ? 'Logging In' : 'Log In'}</button>
        {busy && <p className="muted">The first login after a quiet period can take up to a minute.</p>}
      </form>
    </section>
  )
}
