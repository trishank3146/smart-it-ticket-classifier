import { Fragment, useState } from 'react'
import { CATEGORIES, PRIORITIES, STATUSES } from '../api'
import TicketDetails, { formatTime } from './TicketDetails.jsx'

export default function TicketList({ tickets, filters, onFilterChange, onUpdate, onDelete, onChanged, user }) {
  const [openId, setOpenId] = useState(null)
  const isStaff = user.role === 'agent' || user.role === 'admin'
  const isAdmin = user.role === 'admin'
  const setFilter = (name, value) => onFilterChange({ ...filters, [name]: value })
  const columns = isAdmin ? 8 : 7

  return (
    <section className="card" aria-labelledby="tickets-title">
      <div className="list-header">
        <h2 id="tickets-title">{isStaff ? 'All tickets' : 'My tickets'} ({tickets.length})</h2>
        <div className="filters" role="search" aria-label="Filter tickets">
          <label className="visually-hidden" htmlFor="f-search">Search tickets</label>
          <input id="f-search" placeholder="Search…" value={filters.search}
                 onChange={(e) => setFilter('search', e.target.value)} />
          <label className="visually-hidden" htmlFor="f-category">Category</label>
          <select id="f-category" value={filters.category} onChange={(e) => setFilter('category', e.target.value)}>
            <option value="">All categories</option>
            {CATEGORIES.map((c) => <option key={c}>{c}</option>)}
          </select>
          <label className="visually-hidden" htmlFor="f-priority">Priority</label>
          <select id="f-priority" value={filters.priority} onChange={(e) => setFilter('priority', e.target.value)}>
            <option value="">All priorities</option>
            {PRIORITIES.map((p) => <option key={p}>{p}</option>)}
          </select>
          <label className="visually-hidden" htmlFor="f-status">Status</label>
          <select id="f-status" value={filters.status} onChange={(e) => setFilter('status', e.target.value)}>
            <option value="">All statuses</option>
            {STATUSES.map((s) => <option key={s}>{s}</option>)}
          </select>
          <label className="checkbox">
            <input type="checkbox" checked={filters.overdue === 'true'}
                   onChange={(e) => setFilter('overdue', e.target.checked ? 'true' : '')} />
            Overdue only
          </label>
        </div>
      </div>

      {tickets.length === 0 ? (
        <p className="muted">No tickets match. Raise one above or clear the filters.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <caption className="visually-hidden">Support tickets, most urgent first</caption>
            <thead>
              <tr>
                <th scope="col">#</th>
                <th scope="col">Ticket</th>
                <th scope="col">Category</th>
                <th scope="col">Priority</th>
                <th scope="col">Team</th>
                <th scope="col">Due</th>
                <th scope="col">Status</th>
                {isAdmin && <th scope="col"><span className="visually-hidden">Actions</span></th>}
              </tr>
            </thead>
            <tbody>
              {tickets.map((t) => (
                <Fragment key={t.id}>
                  <tr className={t.is_overdue ? 'row-overdue' : ''}>
                    <td>{t.id}</td>
                    <td>
                      <button type="button" className="link-title"
                              aria-expanded={openId === t.id} aria-controls={`details-${t.id}`}
                              onClick={() => setOpenId(openId === t.id ? null : t.id)}>
                        <span aria-hidden="true">{openId === t.id ? '▾' : '▸'}</span> {t.title}
                      </button>
                      <div className="muted small">{t.requester_email}</div>
                    </td>
                    <td>
                      {isStaff ? (
                        <select aria-label={`Category for ticket ${t.id}`} value={t.category}
                                onChange={(e) => onUpdate(t.id, { category: e.target.value })}>
                          {CATEGORIES.map((c) => <option key={c}>{c}</option>)}
                        </select>
                      ) : t.category}
                      <div className="muted small">
                        {t.manually_corrected ? 'corrected by agent'
                          : `${(t.confidence * 100).toFixed(0)}% confidence`}
                      </div>
                    </td>
                    <td>
                      {isStaff ? (
                        <select aria-label={`Priority for ticket ${t.id}`}
                                className={`pri-${t.priority.toLowerCase()}`} value={t.priority}
                                onChange={(e) => onUpdate(t.id, { priority: e.target.value })}>
                          {PRIORITIES.map((p) => <option key={p}>{p}</option>)}
                        </select>
                      ) : <span className={`tag pri-${t.priority.toLowerCase()}`}>{t.priority}</span>}
                    </td>
                    <td className="small">{t.assigned_team}</td>
                    <td className="small">
                      {formatTime(t.due_at)}
                      {t.is_overdue && <div><span className="tag overdue">Overdue</span></div>}
                    </td>
                    <td>
                      {isStaff ? (
                        <select aria-label={`Status for ticket ${t.id}`} value={t.status}
                                onChange={(e) => onUpdate(t.id, { status: e.target.value })}>
                          {STATUSES.map((s) => <option key={s}>{s}</option>)}
                        </select>
                      ) : t.status}
                    </td>
                    {isAdmin && (
                      <td>
                        <button type="button" className="link danger"
                                aria-label={`Delete ticket ${t.id}`} onClick={() => onDelete(t.id)}>
                          Delete
                        </button>
                      </td>
                    )}
                  </tr>
                  {openId === t.id && (
                    <tr className="details-row" id={`details-${t.id}`}>
                      <td colSpan={columns}>
                        <TicketDetails ticket={t} isStaff={isStaff} onChanged={onChanged} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
