import { useState } from 'react'
import { api } from '../api'

// Login and registration. New accounts are always requesters; an admin can promote them.
export default function LoginPage({ onLoggedIn, message }) {
  const [mode, setMode] = useState('login')
  const [form, setForm] = useState({ name: '', email: '', password: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const handleChange = (e) => setForm({ ...form, [e.target.name]: e.target.value })

  const handleSubmit = async (e) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const result = mode === 'login'
        ? await api.login(form.email, form.password)
        : await api.register(form.name, form.email, form.password)
      onLoggedIn(result)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <main id="main" className="login-wrap">
      <section className="card login-card" aria-labelledby="login-title">
        <h1 id="login-title">Smart IT Support</h1>
        <p className="muted">{mode === 'login' ? 'Log in to raise and track tickets.' : 'Create a requester account.'}</p>

        {message && <p className="notice" role="status">{message}</p>}

        <form onSubmit={handleSubmit} className="form" noValidate>
          {mode === 'register' && (
            <label>
              Full name
              <input name="name" value={form.name} onChange={handleChange} autoComplete="name" required />
            </label>
          )}
          <label>
            Email
            <input name="email" type="email" value={form.email} onChange={handleChange}
                   autoComplete="email" required />
          </label>
          <label>
            Password
            <input name="password" type="password" value={form.password} onChange={handleChange}
                   autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                   minLength={8} required
                   aria-describedby={mode === 'register' ? 'password-help' : undefined} />
            {mode === 'register' && <span id="password-help" className="muted small">At least 8 characters.</span>}
          </label>

          {error && <p className="alert" role="alert">{error}</p>}

          <button type="submit" disabled={busy}>
            {busy ? 'Please wait…' : mode === 'login' ? 'Log in' : 'Create account'}
          </button>
        </form>

        <button type="button" className="link-btn"
                onClick={() => { setMode(mode === 'login' ? 'register' : 'login'); setError('') }}>
          {mode === 'login' ? 'New here? Create an account' : 'Already have an account? Log in'}
        </button>
      </section>
    </main>
  )
}
