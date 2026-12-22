// Small wrapper around fetch for the Flask REST API.
// Sends the logged-in user's JWT with every request.
const BASE = '/api'
const TOKEN_KEY = 'ticket_app_token'

let token = null
try {
  token = window.localStorage.getItem(TOKEN_KEY)
} catch {
  token = null
}
let onUnauthorized = () => {}

export function setToken(value) {
  token = value
  try {
    if (value) window.localStorage.setItem(TOKEN_KEY, value)
    else window.localStorage.removeItem(TOKEN_KEY)
  } catch {
    // storage unavailable (private mode): keep the token in memory only
  }
}

export const hasToken = () => Boolean(token)
export const setUnauthorizedHandler = (handler) => { onUnauthorized = handler }

async function request(path, options = {}) {
  const headers = { 'Content-Type': 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await fetch(`${BASE}${path}`, { ...options, headers })
  if (res.status === 204) return null
  const data = await res.json().catch(() => ({}))
  if (res.status === 401 && token) {
    setToken(null)
    onUnauthorized(data.error || 'Please log in again')
  }
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`)
  return data
}

const post = (path, body) => request(path, { method: 'POST', body: JSON.stringify(body || {}) })
const patch = (path, body) => request(path, { method: 'PATCH', body: JSON.stringify(body) })

export const api = {
  login: (email, password) => post('/auth/login', { email, password }),
  register: (name, email, password) => post('/auth/register', { name, email, password }),
  me: () => request('/auth/me'),

  classify: (text) => post('/classify', { text }),
  createTicket: (ticket) => post('/tickets', ticket),
  listTickets: (filters = {}) => {
    const params = new URLSearchParams(
      Object.entries(filters).filter(([, value]) => value)
    ).toString()
    return request(`/tickets${params ? `?${params}` : ''}`)
  },
  updateTicket: (id, changes) => patch(`/tickets/${id}`, changes),
  deleteTicket: (id) => request(`/tickets/${id}`, { method: 'DELETE' }),
  ticketHistory: (id) => request(`/tickets/${id}/history`),

  runAiTriage: (id) => post(`/tickets/${id}/ai-triage`),
  aiSuggestions: (id) => request(`/tickets/${id}/ai-suggestions`),
  approveSuggestion: (id, body) => post(`/ai-suggestions/${id}/approve`, body),
  rejectSuggestion: (id, note) => post(`/ai-suggestions/${id}/reject`, { note }),

  categoryReport: () => request('/reports/categories'),
  summary: () => request('/reports/summary'),
  modelMetrics: () => request('/model/metrics'),
  retrainModel: () => post('/model/retrain'),

  users: () => request('/users'),
  changeRole: (id, role) => patch(`/users/${id}`, { role }),
}

export const CATEGORIES = [
  'Hardware', 'Software', 'Network', 'Access', 'Email', 'Printer', 'Security', 'Database',
]
export const STATUSES = ['Open', 'In Progress', 'Resolved', 'Closed']
export const PRIORITIES = ['Critical', 'High', 'Medium', 'Low']
export const ROLES = ['requester', 'agent', 'admin']
