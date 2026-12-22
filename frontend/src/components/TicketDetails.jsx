import { useEffect, useState } from 'react'
import { api } from '../api'
import AiTriagePanel from './AiTriagePanel.jsx'

const ACTION_LABELS = {
  created: 'Ticket created',
  status_changed: 'Status changed',
  priority_changed: 'Priority changed',
  category_corrected: 'Category corrected',
  ai_triage_requested: 'AI triage requested',
  ai_suggestion_approved: 'AI suggestion approved',
  ai_suggestion_rejected: 'AI suggestion rejected',
}

export function formatTime(iso) {
  return iso ? new Date(iso).toLocaleString() : '–'
}

// Expanded row: description, SLA times, audit history and (for staff) the AI triage panel
export default function TicketDetails({ ticket, isStaff, onChanged }) {
  const [history, setHistory] = useState([])
  const [version, setVersion] = useState(0)

  useEffect(() => {
    api.ticketHistory(ticket.id).then(setHistory).catch(() => setHistory([]))
  }, [ticket.id, ticket.status, ticket.priority, ticket.category, version])

  const changed = () => {
    setVersion((v) => v + 1)
    onChanged()
  }

  return (
    <div className="details">
      <div>
        <h3>Description</h3>
        <p>{ticket.description}</p>
        <h3>SLA</h3>
        <p className="small">
          Created {formatTime(ticket.created_at)}<br />
          Due {formatTime(ticket.due_at)}
          {ticket.resolved_at && <><br />Resolved {formatTime(ticket.resolved_at)}</>}
        </p>
        <h3>History</h3>
        <ol className="timeline">
          {history.map((h) => (
            <li key={h.id}>
              <strong>{ACTION_LABELS[h.action] || h.action}</strong>
              {h.new_value && `: ${h.old_value ? `${h.old_value} → ` : ''}${h.new_value}`}
              <div className="muted small">{h.changed_by} · {formatTime(h.changed_at)}</div>
            </li>
          ))}
        </ol>
      </div>
      {isStaff && <AiTriagePanel ticket={ticket} onChanged={changed} />}
    </div>
  )
}
