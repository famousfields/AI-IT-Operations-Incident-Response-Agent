import { useCallback, useEffect, useState } from 'react'
import { api } from './api'
import type { Incident, IncidentDetail, Source } from './api'
import { AgentRunsView, Badge, Evidence, Steps } from './AgentRunsView'
import { SAMPLES } from './samples'
import './App.css'

const MAX_CHARS = 1_000_000

function formatTime(iso: string) {
  // Backend timestamps are UTC; SQLite returns them without a zone suffix.
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`)
  return d.toLocaleString()
}

function IncidentView({
  incident,
  onRetry,
  retrying,
}: {
  incident: IncidentDetail
  onRetry: () => void
  retrying: boolean
}) {
  const d = incident.diagnosis
  return (
    <div className="card">
      <div className="card-head">
        <h2>{incident.service ?? 'Unknown service'}</h2>
        <Badge kind={incident.status}>{incident.status}</Badge>
        {d && <Badge kind={`conf-${d.confidence}`}>{d.confidence} confidence</Badge>}
      </div>
      <p className="muted">
        {formatTime(incident.created_at)} · {incident.source}
        {incident.model && ` · ${incident.model}`}
        {incident.input_tokens != null &&
          ` · ${incident.input_tokens} in / ${incident.output_tokens} out tokens`}
      </p>

      {incident.error && (
        <div className={incident.status === 'partial' ? 'warning' : 'error'}>
          {incident.status === 'partial' ? incident.error : `Analysis failed: ${incident.error}`}
        </div>
      )}
      {incident.status !== 'analyzed' && (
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

      {d && (
        <>
          <h3>Summary</h3>
          <p>{d.summary}</p>

          <h3>Probable root cause</h3>
          <p>{d.probable_root_cause}</p>

          <h3>Evidence</h3>
          <Evidence lines={d.evidence} />

          <h3>Recommended steps</h3>
          <p className="muted">Suggestions only — nothing is executed automatically.</p>
          <Steps steps={d.recommended_steps} />
        </>
      )}

      <AgentRunsView runs={incident.agent_runs} attempts={incident.attempts} />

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
  const [formError, setFormError] = useState<string | null>(null)

  const [incidents, setIncidents] = useState<Incident[]>([])
  const [listError, setListError] = useState<string | null>(null)
  const [selected, setSelected] = useState<IncidentDetail | null>(null)
  const [backendUp, setBackendUp] = useState<boolean | null>(null)
  const [retrying, setRetrying] = useState(false)

  const refresh = useCallback(async () => {
    try {
      setIncidents(await api.listIncidents())
      setListError(null)
      setBackendUp(true)
    } catch (e) {
      setListError(e instanceof Error ? e.message : String(e))
      setBackendUp(false)
    }
  }, [])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh()
  }, [refresh])

  async function select(id: string) {
    try {
      setSelected(await api.getIncident(id))
    } catch (e) {
      setListError(e instanceof Error ? e.message : String(e))
    }
  }

  async function retry(id: string) {
    setRetrying(true)
    try {
      setSelected(await api.retryIncident(id))
      await refresh()
    } catch (e) {
      setListError(e instanceof Error ? e.message : String(e))
    } finally {
      setRetrying(false)
    }
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setFormError(null)
    setSubmitting(true)
    try {
      const created = await api.createIncident({
        source,
        service: service.trim() || null,
        logs,
      })
      setSelected(created)
      await refresh()
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err))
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

            <button type="submit" className="primary" disabled={submitting || !logs.trim() || tooLong}>
              {submitting ? 'Running specialist agents…' : 'Analyze'}
            </button>
          </form>

          <div className="card">
            <div className="card-head">
              <h2>Incidents</h2>
              <button type="button" className="chip" onClick={() => void refresh()}>
                Refresh
              </button>
            </div>
            {listError && <div className="error">{listError}</div>}
            {!listError && incidents.length === 0 && <p className="muted">No incidents yet.</p>}
            <ul className="list">
              {incidents.map((i) => (
                <li key={i.id}>
                  <button
                    type="button"
                    className={`list-item ${selected?.id === i.id ? 'active' : ''}`}
                    onClick={() => void select(i.id)}
                  >
                    <span className="title">{i.service ?? 'Unknown service'}</span>
                    <Badge kind={i.status}>{i.status}</Badge>
                    {i.diagnosis && <Badge kind={`conf-${i.diagnosis.confidence}`}>{i.diagnosis.confidence}</Badge>}
                    <span className="muted sub">
                      {i.diagnosis?.probable_root_cause ?? i.error ?? ''}
                    </span>
                    <span className="muted time">{formatTime(i.created_at)}</span>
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
