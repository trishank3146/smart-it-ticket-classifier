import { useCallback, useEffect, useState } from 'react'
import { api, hasToken, setToken, setUnauthorizedHandler } from './api'
import LoginPage from './components/LoginPage.jsx'
import TicketForm from './components/TicketForm.jsx'
import TicketList from './components/TicketList.jsx'
import CategoryReport from './components/CategoryReport.jsx'
import StatCards from './components/StatCards.jsx'
import UsersPanel from './components/UsersPanel.jsx'

const NO_FILTERS = { category: '', status: '', priority: '', search: '', overdue: '' }

export default function App() {
  const [user, setUser] = useState(null)
  const [checking, setChecking] = useState(hasToken())
  const [loginMessage, setLoginMessage] = useState('')

  // Restore the session if a token is saved
  useEffect(() => {
    setUnauthorizedHandler((message) => { setUser(null); setLoginMessage(message) })
    if (!hasToken()) return
    api.me().then(setUser).catch(() => setToken(null)).finally(() => setChecking(false))
  }, [])

  const handleLoggedIn = ({ token, user: loggedIn }) => {
    setToken(token)
    setLoginMessage('')
    setUser(loggedIn)
  }

  const logout = () => {
    setToken(null)
    setUser(null)
  }

  if (checking) return <p className="app" role="status">Loading…</p>
  if (!user) return <LoginPage onLoggedIn={handleLoggedIn} message={loginMessage} />
  return <Dashboard user={user} onLogout={logout} />
}

function Dashboard({ user, onLogout }) {
  const isStaff = user.role === 'agent' || user.role === 'admin'
  const isAdmin = user.role === 'admin'

  const [tickets, setTickets] = useState([])
  const [filters, setFilters] = useState(NO_FILTERS)
  const [report, setReport] = useState([])
  const [summary, setSummary] = useState(null)
  const [metrics, setMetrics] = useState(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [retraining, setRetraining] = useState(false)

  const refresh = useCallback(async () => {
    try {
      setTickets(await api.listTickets(filters))
      if (isStaff) {
        const [reportData, summaryData] = await Promise.all([api.categoryReport(), api.summary()])
        setReport(reportData)
        setSummary(summaryData)
      }
      setError('')
    } catch (err) {
      setError(`Could not load data: ${err.message}`)
    }
  }, [filters, isStaff])

  useEffect(() => {
    refresh()
  }, [refresh])

  useEffect(() => {
    if (isStaff) api.modelMetrics().then(setMetrics).catch(() => {})
  }, [isStaff])

  const handleUpdate = async (id, changes) => {
    try {
      await api.updateTicket(id, changes)
      refresh()
    } catch (err) {
      setError(err.message)
    }
  }

  const handleDelete = async (id) => {
    if (!window.confirm('Delete this ticket and its history?')) return
    try {
      await api.deleteTicket(id)
      setNotice(`Ticket #${id} deleted`)
      refresh()
    } catch (err) {
      setError(err.message)
    }
  }

  const handleRetrain = async () => {
    setRetraining(true)
    try {
      const result = await api.retrainModel()
      setNotice(`${result.message}. Test accuracy: ${(result.accuracy * 100).toFixed(1)}%`)
      setMetrics(await api.modelMetrics())
    } catch (err) {
      setError(err.message)
    } finally {
      setRetraining(false)
    }
  }

  const corrections = summary?.manually_corrected || 0

  return (
    <>
      <a href="#main" className="skip-link">Skip to main content</a>
      <div className="app">
        <header className="header">
          <div>
            <h1>Smart IT Support Ticket Classifier</h1>
            <p className="muted">Tickets are automatically categorised, prioritised and routed, with an AI triage
              assistant that support agents review and approve.</p>
          </div>
          <div className="header-side">
            <div className="user-box">
              <span>{user.name}</span>
              <span className={`role role-${user.role}`}>{user.role}</span>
              <button type="button" className="small-btn secondary" onClick={onLogout}>Log out</button>
            </div>
            {metrics && (
              <div className="model-badge">
                <span>Model accuracy <strong>{(metrics.accuracy * 100).toFixed(1)}%</strong></span>
                {isAdmin && (
                  <button type="button" className="small-btn" onClick={handleRetrain}
                          disabled={retraining || corrections === 0}
                          title="Adds tickets that agents re-categorised to the training data">
                    {retraining ? 'Retraining…' : `Retrain with ${corrections} correction(s)`}
                  </button>
                )}
              </div>
            )}
          </div>
        </header>

        <div aria-live="assertive">{error && <div className="alert" role="alert">{error}</div>}</div>
        <div aria-live="polite">
          {notice && (
            <div className="notice" role="status">
              {notice}
              <button type="button" className="link-btn" onClick={() => setNotice('')}>Dismiss</button>
            </div>
          )}
        </div>

        <main id="main" tabIndex={-1}>
          {isStaff && <StatCards summary={summary} />}

          <div className={isStaff ? 'layout' : 'layout single'}>
            <TicketForm onCreated={refresh} isStaff={isStaff} />
            {isStaff && <CategoryReport rows={report} />}
          </div>

          <TicketList
            tickets={tickets}
            filters={filters}
            onFilterChange={setFilters}
            onUpdate={handleUpdate}
            onDelete={handleDelete}
            onChanged={refresh}
            user={user}
          />

          {isAdmin && <UsersPanel currentUser={user} />}
        </main>

        <footer className="footer">
          Built by Segu Gopi Trishank · React.js · Flask · MySQL · scikit-learn · LLM agent
        </footer>
      </div>
    </>
  )
}
