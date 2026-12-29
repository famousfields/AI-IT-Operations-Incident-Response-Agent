import { useEffect, useState } from 'react'
import { api } from './api'
import type { AuditEvent, IncidentDetail, QueuedAction, ResolutionCreate, SimilarIncident } from './api'
import { Badge } from './AgentRunsView'
import { formatTime } from './format'
import { useReviewer } from './useReviewer'

export function Similar({ incidentId, onOpen }: { incidentId: string; onOpen: (id: string) => void }) {
  const [matches, setMatches] = useState<SimilarIncident[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let current = true
    api
      .similarIncidents(incidentId)
      .then((m) => current && setMatches(m))
      .catch((e: unknown) => current && setError(e instanceof Error ? e.message : String(e)))
    return () => {
      current = false
    }
  }, [incidentId])

  if (error) return <div className="error">Could not load similar incidents: {error}</div>
  if (matches.length === 0) return null
  return (
    <>
      <h3>Similar past incidents</h3>
      <ul className="list">
        {matches.map((m) => (
          <li key={m.id}>
            <button type="button" className="list-item" onClick={() => onOpen(m.id)}>
              <span className="title">{m.service ?? 'Unknown service'}</span>
              <Badge kind={m.exact_match ? 'ok' : 'skipped'}>
                {m.exact_match ? 'same errors' : `${Math.round(m.score * 100)}% alike`}
              </Badge>
              <span className="muted wrap">{m.root_cause}</span>
              {m.resolution_notes && <span className="wrap">Fixed by: {m.resolution_notes}</span>}
              <span className="muted time">{formatTime(m.created_at)}</span>
            </button>
          </li>
        ))}
      </ul>
    </>
  )
}

export function Resolution({
  incident,
  onSubmit,
}: {
  incident: IncidentDetail
  onSubmit: (action: 'resolve' | 'reopen', payload: ResolutionCreate) => Promise<boolean>
}) {
  const [reviewer, setReviewer] = useReviewer()
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState(false)
  const resolved = incident.resolved_at !== null
  const ready = reviewer.trim() !== '' && notes.trim().length >= 10 && !busy

  async function submit() {
    setBusy(true)
    if (await onSubmit(resolved ? 'reopen' : 'resolve', { reviewer, notes })) setNotes('')
    setBusy(false)
  }

  return (
    <>
      <h3>Resolution</h3>
      {incident.resolved_at && (
        <p>
          {incident.resolution_notes}{' '}
          <span className="muted">
            {incident.resolved_by}, {formatTime(incident.resolved_at)}
          </span>
        </p>
      )}
      <details className="inline">
        <summary>{resolved ? 'Reopen this incident' : 'Mark as resolved'}</summary>
        <label>
          Your name
          <input value={reviewer} maxLength={100} onChange={(e) => setReviewer(e.target.value)} />
        </label>
        <label>
          {resolved ? 'Why is it open again?' : 'What fixed it? Similar incidents will show this.'}{' '}
          (at least 10 characters)
          <input value={notes} maxLength={2000} onChange={(e) => setNotes(e.target.value)} />
        </label>
        <button type="button" className="chip" disabled={!ready} onClick={() => void submit()}>
          {resolved ? 'Reopen' : 'Resolve'}
        </button>
      </details>
    </>
  )
}

const EVENTS: Record<string, string> = {
  submitted: 'Submitted',
  seen_again: 'Same errors reported again',
  retry_requested: 'Retry requested',
  analysis_finished: 'Analysis finished',
  action_approve: 'Action approved',
  action_reject: 'Action rejected',
  action_executed: 'Action carried out',
  resolved: 'Resolved',
  reopened: 'Reopened',
}

export function History({ events }: { events: AuditEvent[] }) {
  return (
    <details>
      <summary>History ({events.length})</summary>
      <ul className="history">
        {events.map((e, i) => (
          <li key={i}>
            <strong>{EVENTS[e.event] ?? e.event}</strong>{' '}
            <span className="muted">
              {e.actor}, {formatTime(e.created_at)}
            </span>
            {[e.details.status, e.details.action, e.details.justification, e.details.notes]
              .filter((d) => typeof d === 'string')
              .map((d, j) => (
                <div key={j} className="muted">
                  {d}
                </div>
              ))}
          </li>
        ))}
      </ul>
    </details>
  )
}

export function Queue({
  waiting,
  approved,
  onOpen,
}: {
  waiting: QueuedAction[]
  approved: QueuedAction[]
  onOpen: (id: string) => void
}) {
  if (waiting.length + approved.length === 0) return null
  return (
    <div className="card">
      <h2>Actions for you</h2>
      {[
        { title: 'Needs approval', items: waiting },
        { title: 'Approved, not yet carried out', items: approved },
      ]
        .filter((group) => group.items.length > 0)
        .map((group) => (
          <div key={group.title}>
            <h3>
              {group.title} ({group.items.length})
            </h3>
            <ul className="list scroll">
              {group.items.map((q) => (
                <li key={q.action.action_id}>
                  <button type="button" className="list-item" onClick={() => onOpen(q.incident_id)}>
                    <span className="title">{q.service}</span>
                    <Badge kind={q.action.risk}>{q.action.risk}</Badge>
                    <Badge kind={`sev-${q.severity}`}>{q.severity}</Badge>
                    <span className="muted wrap">{q.action.description}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ))}
    </div>
  )
}
