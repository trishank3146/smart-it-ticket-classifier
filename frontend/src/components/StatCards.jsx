export default function StatCards({ summary }) {
  if (!summary) return null
  const open = (summary.by_status['Open'] || 0) + (summary.by_status['In Progress'] || 0)
  const urgent = (summary.by_priority['Critical'] || 0) + (summary.by_priority['High'] || 0)
  const pct = (value) => (value === null || value === undefined ? '–' : `${value}%`)

  const cards = [
    { label: 'Total tickets', value: summary.total_tickets },
    { label: 'Open / in progress', value: open },
    { label: 'High + critical', value: urgent },
    { label: 'Overdue (SLA breached)', value: summary.overdue, warn: summary.overdue > 0 },
    { label: 'Resolved within SLA', value: pct(summary.sla_compliance_pct) },
    { label: 'AI suggestions approved', value: pct(summary.ai_approval_rate_pct) },
  ]

  return (
    <ul className="stats" aria-label="Ticket statistics">
      {cards.map((c) => (
        <li className={`stat${c.warn ? ' stat-warn' : ''}`} key={c.label}>
          <span className="stat-value">{c.value}</span>
          <span className="stat-label">{c.label}</span>
        </li>
      ))}
    </ul>
  )
}
