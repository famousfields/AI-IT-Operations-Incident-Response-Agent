import { useCallback, useEffect, useState } from 'react'
import { Actions } from './Actions'
import { api, inProgress } from './api'
import type {
  DecisionCreate,
  Incident,
  IncidentDetail,
  IncidentFilters,
  QueuedAction,
  ResolutionCreate,
  Severity,
  Source,
} from './api'
import { AgentRunsView, Badge, Evidence } from './AgentRunsView'
import { formatTime } from './format'
import { History, Queue, Resolution, Similar } from './IncidentPanels'
import { SAMPLES } from './samples'
import './App.css'

const MAX_CHARS = 1_000_000
const POLL_MS = 2000

const message = (e: unknown) => (e instanceof Error ? e.message : String(e))

type View = 'open' | 'resolved' | 'failed' | 'all'
const VIEWS: Record<View, IncidentFilters> = {
  open: { resolved: false },
  resolved: { resolved: true },
  failed: { status: 'failed' },
  all: {},
}

function IncidentView({
  incident,
  onRetry,
  retrying,
  onDecide,
  onResolution,
  onOpen,
}: {
  incident: IncidentDetail
  onRetry: () => void
  retrying: boolean
  onDecide: (actionId: string, payload: DecisionCreate) => Promise<void>
  onResolution: (action: 'resolve' | 'reopen', payload: ResolutionCreate) => Promise<boolean>
  onOpen: (id: string) => void
}) {
  const r = incident.report
  const running = inProgress(incident)
  const resolved = incident.resolved_at !== null
  return (
    <div className="card">
      <div className="card-head">
        <h2>{r?.affected_service ?? incident.service ?? 'Unknown service'}</h2>
        <Badge kind={incident.status}>{incident.status}</Badge>
        {resolved && <Badge kind="ok">resolved</Badge>}
        {r && <Badge kind={`sev-${r.severity}`}>{r.severity} severity</Badge>}
        {r && <Badge kind={`conf-${r.confidence}`}>{r.confidence} confidence</Badge>}
      </div>
      <p className="muted">
        ID {incident.id}
        <br />
        {formatTime(incident.created_at)} · {incident.source}
        {incident.model && ` · ${incident.model}`}
        {incident.input_tokens != null &&
          ` · ${incident.input_tokens} in / ${incident.output_tokens} out tokens`}
        {incident.occurrences > 1 && (
          <>
            <br />
            Reported {incident.occurrences} times
            {incident.last_seen_at && `, last ${formatTime(incident.last_seen_at)}`}
          </>
        )}
      </p>

      {running && (
        <div className="progress" role="status">
          {incident.status === 'queued' ? 'Waiting for a free analyst…' : 'The agents are reading the logs…'}{' '}
          This page updates by itself.
        </div>
      )}

      {incident.error && !running && (
        <div className={incident.status === 'partial' ? 'warning' : 'error'}>
          {incident.status === 'failed' ? `Analysis failed: ${incident.error}` : incident.error}
        </div>
      )}
      {!running && !resolved && (incident.status !== 'analyzed' || !r) && (
        <button type="button" className="chip" onClick={onRetry} disabled={retrying}>
          {retrying ? 'Retrying…' : 'Retry analysis'}
        </button>
      )}

      {incident.warnings.length > 0 && (
        <div className="warning">
          <ul>
            {incident.warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      {r && (
        <>
          <h3>Root cause</h3>
          <p>{r.root_cause}</p>

          <h3>What the logs show</h3>
          <p>{r.log_description}</p>

          {r.log_groups.length > 0 && (
            <>
              <h3>Related log lines</h3>
              {r.log_groups.map((g, i) => (
                <details className="agent-run" key={i}>
                  <summary>
                    <span className="agent-title">{g.title}</span>
                    <span className="muted">{g.description}</span>
                  </summary>
                  <Evidence lines={g.lines} />
                </details>
              ))}
            </>
          )}

          <h3>Evidence</h3>
          <Evidence lines={r.evidence} />

          <h3>Recommended actions</h3>
          <p className="muted">Suggestions only — nothing is executed automatically.</p>
          <Actions
            actions={r.recommended_actions}
            locked={resolved || running}
            onDecide={onDecide}
          />
        </>
      )}

      <Similar key={incident.id} incidentId={incident.id} onOpen={onOpen} />
      {!running && <Resolution key={`resolution-${incident.id}`} incident={incident} onSubmit={onResolution} />}

      <AgentRunsView runs={incident.agent_runs} attempts={incident.attempts} />

      <History events={incident.audit_events} />

      <details>
        <summary>Raw logs</summary>
        <pre className="logs">{incident.raw_logs}</pre>
      </details>
    </div>
  )
}

export default function App() {
  const [service, setService] = useState('')
  const [source, setSource] = useState<Source>('log')
  const [logs, setLogs] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [formError, setFormError] = useState<string | null>(null)

  const [incidents, setIncidents] = useState<Incident[]>([])
  const [listError, setListError] = useState<string | null>(null)
  const [selected, setSelected] = useState<IncidentDetail | null>(null)
  const [backendUp, setBackendUp] = useState<boolean | null>(null)
  const [retrying, setRetrying] = useState(false)
  const [view, setView] = useState<View>('open')
  const [severity, setSeverity] = useState<Severity | ''>('')
  const [queue, setQueue] = useState<{ waiting: QueuedAction[]; approved: QueuedAction[] }>({
    waiting: [],
    approved: [],
  })

  const refresh = useCallback(async () => {
    try {
      const [list, waiting, approved] = await Promise.all([
        api.listIncidents({ ...VIEWS[view], severity: severity || undefined }),
        api.listActions('required'),
        api.listActions('approved'),
      ])
      setIncidents(list)
      setQueue({ waiting, approved })
      setListError(null)
      setBackendUp(true)
    } catch (e) {
      setListError(message(e))
      setBackendUp(false)
    }
  }, [view, severity])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh()
  }, [refresh])

  // Poll while an analysis is running.
  const selectedId = selected && inProgress(selected) ? selected.id : null
  const polling = selectedId !== null || incidents.some(inProgress)
  useEffect(() => {
    if (!polling) return
    const timer = setInterval(async () => {
      if (selectedId) {
        try {
          const latest = await api.getIncident(selectedId)
          setSelected((current) => (current?.id === selectedId ? latest : current))
        } catch {
          /* refresh() below reports that the backend is unreachable */
        }
      }
      await refresh()
    }, POLL_MS)
    return () => clearInterval(timer)
  }, [polling, selectedId, refresh])

  async function select(id: string) {
    setNotice(null)
    try {
      setSelected(await api.getIncident(id))
    } catch (e) {
      setListError(message(e))
    }
  }

  /** Run a change to the selected incident. False if it failed; the error is then on screen. */
  async function change(update: Promise<IncidentDetail>) {
    try {
      setSelected(await update)
      await refresh()
      return true
    } catch (e) {
      setListError(message(e))
      return false
    }
  }

  async function retry(id: string) {
    setRetrying(true)
    await change(api.retryIncident(id))
    setRetrying(false)
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setFormError(null)
    setNotice(null)
    setSubmitting(true)
    try {
      const result = await api.createIncident({ source, service: service.trim() || null, logs })
      setSelected(result)
      if (result.occurrences > 1) {
        setNotice('An open incident already has these errors, so this was added to it.')
      }
      await refresh()
    } catch (err) {
      setFormError(message(err))
    } finally {
      setSubmitting(false)
    }
  }

  const tooLong = logs.length > MAX_CHARS

  return (
    <div className="app">
      <header>
        <h1>AI Incident Response Agent</h1>
        <span className="muted">lead agent → security · performance · database → root cause</span>
        <span className={`dot ${backendUp === null ? '' : backendUp ? 'up' : 'down'}`}>
          {backendUp === null ? 'checking…' : backendUp ? 'backend online' : 'backend offline'}
        </span>
      </header>

      <main>
        <section className="col">
          <form className="card" onSubmit={submit}>
            <h2>New incident</h2>

            <div className="samples">
              <span className="muted">Load sample:</span>
              {SAMPLES.map((s) => (
                <button
                  type="button"
                  key={s.label}
                  className="chip"
                  onClick={() => {
                    setService(s.service)
                    setLogs(s.logs)
                    setSource('log')
                  }}
                >
                  {s.label}
                </button>
              ))}
            </div>

            <div className="row">
              <label>
                Service
                <input
                  value={service}
                  onChange={(e) => setService(e.target.value)}
                  placeholder="e.g. checkout-api"
                />
              </label>
              <label>
                Source
                <select value={source} onChange={(e) => setSource(e.target.value as Source)}>
                  <option value="log">Application logs</option>
                  <option value="error_report">Error report</option>
                  <option value="alert">Alert</option>
                </select>
              </label>
            </div>

            <label>
              Logs
              <textarea
                value={logs}
                onChange={(e) => setLogs(e.target.value)}
                placeholder="Paste application logs, a stack trace, or an alert payload…"
                rows={12}
                spellCheck={false}
              />
            </label>
            <div className={`muted counter ${tooLong ? 'over' : ''}`}>
              {logs.length.toLocaleString()} / {MAX_CHARS.toLocaleString()} characters · long logs
              are trimmed to the start, end and error context
            </div>

            {formError && <div className="error">{formError}</div>}
            {notice && <div className="warning">{notice}</div>}

            <button type="submit" className="primary" disabled={submitting || !logs.trim() || tooLong}>
              {submitting ? 'Submitting…' : 'Analyze'}
            </button>
          </form>

          <Queue waiting={queue.waiting} approved={queue.approved} onOpen={(id) => void select(id)} />

          <div className="card">
            <div className="card-head">
              <h2>Incidents</h2>
              <button type="button" className="chip" onClick={() => void refresh()}>
                Refresh
              </button>
            </div>
            <div className="row">
              <label>
                Show
                <select value={view} onChange={(e) => setView(e.target.value as View)}>
                  <option value="open">Open</option>
                  <option value="resolved">Resolved</option>
                  <option value="failed">Failed analysis</option>
                  <option value="all">All</option>
                </select>
              </label>
              <label>
                Severity
                <select value={severity} onChange={(e) => setSeverity(e.target.value as Severity | '')}>
                  <option value="">Any</option>
                  <option value="critical">Critical</option>
                  <option value="high">High</option>
                  <option value="medium">Medium</option>
                  <option value="low">Low</option>
                </select>
              </label>
            </div>
            {listError && <div className="error">{listError}</div>}
            {!listError && incidents.length === 0 && <p className="muted">No incidents match.</p>}
            <ul className="list">
              {incidents.map((i) => (
                <li key={i.id}>
                  <button
                    type="button"
                    className={`list-item ${selected?.id === i.id ? 'active' : ''}`}
                    onClick={() => void select(i.id)}
                  >
                    <span className="title">{i.report?.affected_service ?? i.service ?? 'Unknown service'}</span>
                    <Badge kind={i.status}>{i.status}</Badge>
                    {i.report && <Badge kind={`sev-${i.report.severity}`}>{i.report.severity}</Badge>}
                    <span className="muted sub">
                      {i.report?.root_cause ?? i.error ?? ''}
                    </span>
                    <span className="muted time">
                      {formatTime(i.last_seen_at ?? i.created_at)}
                      {i.occurrences > 1 && ` · reported ${i.occurrences} times`}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </section>

        <section className="col">
          {selected ? (
            <IncidentView
              incident={selected}
              onRetry={() => void retry(selected.id)}
              retrying={retrying}
              onDecide={async (actionId, payload) => {
                await change(api.decideAction(selected.id, actionId, payload))
              }}
              onResolution={(action, payload) =>
                change(api.setResolution(selected.id, action, payload))
              }
              onOpen={(id) => void select(id)}
            />
          ) : (
            <div className="card empty">
              <p>Submit logs or pick an incident to see the agents' diagnosis.</p>
            </div>
          )}
        </section>
      </main>
    </div>
  )
}
