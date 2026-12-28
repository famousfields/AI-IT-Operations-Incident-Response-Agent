import { useState } from 'react'
import type { Approval, DecisionCreate, ReportAction } from './api'
import { Badge } from './AgentRunsView'

const LABELS: Record<Approval, string> = {
  automatic: 'automatic',
  required: 'needs approval',
  approved: 'approved',
  rejected: 'rejected',
  prohibited: 'prohibited',
}

const KINDS: Record<Approval, string> = {
  automatic: 'safe',
  required: 'caution',
  approved: 'safe',
  rejected: 'destructive',
  prohibited: 'destructive',
}

type Decide = (actionId: string, payload: DecisionCreate) => Promise<void>

function Action({ action, onDecide }: { action: ReportAction; onDecide: Decide }) {
  const [reviewer, setReviewer] = useState('')
  const [justification, setJustification] = useState('')
  const [busy, setBusy] = useState(false)
  const decidable = action.approval !== 'automatic' && action.approval !== 'prohibited'
  const ready = reviewer.trim() !== '' && justification.trim().length >= 10 && !busy

  async function decide(decision: DecisionCreate['decision']) {
    setBusy(true)
    try {
      await onDecide(action.action_id, { decision, reviewer, justification })
    } finally {
      setBusy(false)
    }
  }

  return (
    <li className={`step step-${action.risk}`}>
      <Badge kind={action.risk}>{action.risk}</Badge>{' '}
      <Badge kind={KINDS[action.approval]}>{LABELS[action.approval]}</Badge> {action.description}
      {action.command && <pre>{action.command}</pre>}
      {action.command_withheld && (
        <p className="muted">
          {action.approval === 'prohibited'
            ? 'Command blocked by policy.'
            : 'Command hidden until approved.'}
        </p>
      )}
      {decidable && (
        <details>
          <summary>Record a decision</summary>
          <label>
            Your name
            <input value={reviewer} onChange={(e) => setReviewer(e.target.value)} />
          </label>
          <label>
            Justification (at least 10 characters)
            <input value={justification} onChange={(e) => setJustification(e.target.value)} />
          </label>
          <button type="button" className="chip" disabled={!ready} onClick={() => void decide('approve')}>
            Approve
          </button>{' '}
          <button type="button" className="chip" disabled={!ready} onClick={() => void decide('reject')}>
            Reject
          </button>
        </details>
      )}
    </li>
  )
}

export function Actions({ actions, onDecide }: { actions: ReportAction[]; onDecide: Decide }) {
  return (
    <ol className="steps">
      {actions.map((a) => (
        <Action key={a.action_id} action={a} onDecide={onDecide} />
      ))}
    </ol>
  )
}
