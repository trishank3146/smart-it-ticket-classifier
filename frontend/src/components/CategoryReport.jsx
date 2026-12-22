// Category-based report: a simple bar chart built with plain CSS.
// The numbers are also in the text, so the chart works with screen readers.
export default function CategoryReport({ rows }) {
  const max = Math.max(1, ...rows.map((r) => r.total_tickets))

  return (
    <section className="card" aria-labelledby="report-title">
      <h2 id="report-title">Tickets by category</h2>
      {rows.length === 0 ? (
        <p className="muted">The report fills in as tickets are raised.</p>
      ) : (
        <ul className="bars">
          {rows.map((r) => (
            <li className="bar-row" key={r.category}>
              <span className="bar-label">{r.category}</span>
              <div className="bar-track" aria-hidden="true">
                <div className={`bar-fill cat-${r.category.toLowerCase()}`}
                     style={{ width: `${(r.total_tickets / max) * 100}%` }} />
              </div>
              <span className="bar-value">
                {r.total_tickets}
                <span className="muted small"> · {r.open_tickets} open</span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
