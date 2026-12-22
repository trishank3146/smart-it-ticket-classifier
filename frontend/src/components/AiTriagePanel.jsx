import { useEffect, useState } from 'react'
import { api } from '../api'

// AI triage assistant: the agent proposes, a human support agent decides.
export default function AiTriagePanel({ ticket, onChanged }) {
  const [suggestions, setSuggestions] = useState([])
  const [running, setRunning] = useState(false)
  const [error, setError] = useState('')

  const load = () => api.aiSuggestions(ticket.id).then(setSuggestions).catch(() => setSuggestions([]))

  useEffect(() => {
    load()
  }, [ticket.id])   // eslint-disable-line react-hooks/exhaustive-deps

  const runAgent = async () => {
    setRunning(true)
    setError('')
    try {
      await api.runAiTriage(ticket.id)
      await load()
      onChanged()
    } catch (err) {
      setError(err.message)
    } finally {
      setRunning(false)
    }
  }

  const pending = suggestions.find((s) => s.status === 'pending')
  const reviewed = suggestions.filter((s) => s.status !== 'pending')

  return (
    <section className="ai-panel" aria-labelledby={`ai-title-${ticket.id}`}>
      <div className="ai-head">
        <h3 id={`ai-title-${ticket.id}`}>AI triage assistant</h3>
        {!pending && (
          <button type="button" className="small-btn" onClick={runAgent} disabled={running}>
            {running ? 'Agent working…' : 'Run AI triage'}
          </button>
        )}
      </div>
      <p className="muted small">The agent searches the knowledge base and similar tickets, then suggests a
        triage. Nothing changes until you approve it.</p>
      <div aria-live="polite">
        {running && <p className="small" role="status">Running agent…</p>}
        {error && <p className="alert" role="alert">{error}</p>}
      </div>

      {pending && <PendingSuggestion suggestion={pending} ticket={ticket}
                                     onDone={async () => { await load(); onChanged() }} />}

      {reviewed.length > 0 && (
        <ul className="reviewed">
          {reviewed.map((s) => (
            <li key={s.id} className="small">
              <span className={`tag ${s.status === 'approved' ? 'ok' : 'no'}`}>{s.status}</span>{' '}
              Suggestion #{s.id} ({s.category}, {s.priority}) by {s.reviewed_by}
              {s.review_note && <> · “{s.review_note}”</>}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function PendingSuggestion({ suggestion, ticket, onDone }) {
  const [reply, setReply] = useState(suggestion.suggested_reply)
  const [applyCategory, setApplyCategory] = useState(suggestion.category !== ticket.category)
  const [applyPriority, setApplyPriority] = useState(suggestion.priority !== ticket.priority)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const id = suggestion.id

  const decide = async (approve) => {
    setBusy(true)
    setError('')
    try {
      if (approve) {
        await api.approveSuggestion(id, {
          final_reply: reply, apply_category: applyCategory, apply_priority: applyPriority, note,
        })
      } else {
        await api.rejectSuggestion(id, note)
      }
      await onDone()
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <div className="suggestion">
      <p className="small">
        <span className={`tag ${suggestion.source === 'llm' ? 'src-llm' : 'src-fallback'}`}>
          {suggestion.source === 'llm' ? 'LLM' : 'Fallback'}
        </span>{' '}
        <span className="muted">{suggestion.model}</span>
      </p>
      <p><strong>Summary:</strong> {suggestion.summary}</p>

      <fieldset>
        <legend>Apply to ticket</legend>
        <label className="checkbox">
          <input type="checkbox" checked={applyCategory} onChange={(e) => setApplyCategory(e.target.checked)} />
          Category: {ticket.category} → <strong>{suggestion.category}</strong>
        </label>
        <label className="checkbox">
          <input type="checkbox" checked={applyPriority} onChange={(e) => setApplyPriority(e.target.checked)} />
          Priority: {ticket.priority} → <strong>{suggestion.priority}</strong>
        </label>
      </fieldset>

      <label className="block-label" htmlFor={`reply-${id}`}>Reply to the user (you can edit it)</label>
      <textarea id={`reply-${id}`} rows={4} value={reply} onChange={(e) => setReply(e.target.value)} />

      {suggestion.next_steps.length > 0 && (
        <>
          <h4>Suggested next steps</h4>
          <ol className="small">{suggestion.next_steps.map((s, i) => <li key={i}>{s}</li>)}</ol>
        </>
      )}
      <p className="small"><strong>Sources:</strong> {suggestion.kb_references.join(', ') || 'none'}</p>

      <details className="small">
        <summary>Agent tool calls ({suggestion.tool_trace.length})</summary>
        <ol>
          {suggestion.tool_trace.map((t, i) => (
            <li key={i}><code>{t.tool}</code> <span className="muted">{JSON.stringify(t.input).slice(0, 80)}</span></li>
          ))}
        </ol>
      </details>

      <label className="block-label" htmlFor={`note-${id}`}>Review note (optional)</label>
      <input id={`note-${id}`} value={note} onChange={(e) => setNote(e.target.value)} />

      {error && <p className="alert" role="alert">{error}</p>}
      <div className="actions">
        <button type="button" onClick={() => decide(true)} disabled={busy}>Approve</button>
        <button type="button" className="secondary" onClick={() => decide(false)} disabled={busy}>Reject</button>
      </div>
    </div>
  )
}
