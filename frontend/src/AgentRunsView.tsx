import type { AgentRun, RecommendedStep } from './api'

const TITLES: Record<string, string> = {
  security: 'Security',
  performance: 'Performance',
  database: 'Database',
  root_cause: 'Root cause (lead)',
  validation: 'Output validation',
}

export function Badge({ kind, children }: { kind: string; children: React.ReactNode }) {
  return <span className={`badge badge-${kind}`}>{children}</span>
}

export function Evidence({ lines }: { lines: string[] }) {
  return (
    <ul className="evidence">
      {lines.map((line, i) => (
        <li key={i}>
          <code>{line}</code>
        </li>
      ))}
    </ul>
  )
}

export function Steps({ steps }: { steps: RecommendedStep[] }) {
  return (
    <ol className="steps">
      {steps.map((s, i) => (
        <li key={i} className={`step step-${s.risk}`}>
          <Badge kind={s.risk}>{s.risk}</Badge> {s.description}
          {s.command && <pre>{s.command}</pre>}
        </li>
      ))}
    </ol>
  )
}

function meta(run: AgentRun) {
  return [
    run.provider && run.model ? `${run.provider} · ${run.model}` : null,
    run.latency_ms != null ? `${(run.latency_ms / 1000).toFixed(1)}s` : null,
    run.input_tokens != null ? `${run.input_tokens} in / ${run.output_tokens ?? 0} out` : null,
  ]
    .filter(Boolean)
    .join(' · ')
}

function RunView({ run }: { run: AgentRun }) {
  const f = run.finding
  return (
    <details className="agent-run">
      <summary>
        <span className="agent-title">{TITLES[run.agent] ?? run.agent}</span>
        <Badge kind={run.status}>{run.status}</Badge>
        {f && !f.relevant && <Badge kind="skipped">not relevant</Badge>}
        {f?.relevant && <Badge kind={`conf-${f.confidence}`}>{f.confidence}</Badge>}
        <span className="muted">{meta(run)}</span>
      </summary>
      {run.error && <p className="muted">{run.error}</p>}
      {f && (
        <div className="agent-body">
          <p>{f.summary}</p>
          {f.suspected_cause && (
            <p>
              <strong>Suspected cause:</strong> {f.suspected_cause}
            </p>
          )}
          {f.evidence.length > 0 && <Evidence lines={f.evidence} />}
          {f.recommended_steps.length > 0 && <Steps steps={f.recommended_steps} />}
        </div>
      )}
      {run.agent === 'root_cause' && run.status === 'ok' && (
        <p className="muted">Synthesized the diagnosis above from the specialist findings.</p>
      )}
    </details>
  )
}

export function AgentRunsView({ runs, attempts }: { runs: AgentRun[]; attempts: number }) {
  const latest = runs.filter((r) => r.attempt === attempts)
  if (latest.length === 0) return null
  return (
    <>
      <h3>Agent findings{attempts > 1 && ` · attempt ${attempts}`}</h3>
      <div className="agent-runs">
        {latest.map((r, i) => (
          <RunView key={`${r.agent}-${i}`} run={r} />
        ))}
      </div>
    </>
  )
}
