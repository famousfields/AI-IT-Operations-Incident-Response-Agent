import { useState } from 'react'
import type { Approval, DecisionCreate, ReportAction } from './api'
import { Badge } from './AgentRunsView'
import { useReviewer } from './useReviewer'

const LABELS: Record<Approval, string> = {
  automatic: 'automatic',
  required: 'needs approval',
  approved: 'approved',
  rejected: 'rejected',
  executed: 'carried out',
  prohibited: 'prohibited',
}

const KINDS: Record<Approval, string> = {
  automatic: 'safe',
  required: 'caution',
  approved: 'safe',
  rejected: 'destructive',
  executed: 'safe',
  prohibited: 'destructive',
}

// Mirrors ALLOWED_DECISIONS in the backend, which enforces it.
const CHOICES: Partial<Record<Approval, { decision: DecisionCreate['decision']; label: string }[]>> = {
  required: [
    { decision: 'approve', label: 'Approve' },
    { decision: 'reject', label: 'Reject' },
  ],
  approved: [
    { decision: 'executed', label: 'I carried it out' },
    { decision: 'reject', label: 'Withdraw approval' },
  ],
  rejected: [{ decision: 'approve', label: 'Approve' }],
}

type Decide = (actionId: string, payload: DecisionCreate) => Promise<void>

function Action({
  action,
  locked,
  onDecide,
}: {
  action: ReportAction
  locked: boolean
  onDecide: Decide
}) {
  const [reviewer, setReviewer] = useReviewer()
  const [justification, setJustification] = useState('')
  const [busy, setBusy] = useState(false)
  const choices = locked ? [] : (CHOICES[action.approval] ?? [])
  const ready = reviewer.trim() !== '' && justification.trim().length >= 10 && !busy

  async function decide(decision: DecisionCreate['decision']) {
    setBusy(true)
    try {
      await onDecide(action.action_id, { decision, reviewer, justification })
      setJustification('')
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
      {choices.length > 0 && (
        <details>
          <summary>Record a decision</summary>
          <label>
            Your name
            <input value={reviewer} onChange={(e) => setReviewer(e.target.value)} />
          </label>
          <label>
            {action.approval === 'approved' ? 'Outcome or reason' : 'Justification'} (at least 10 characters)
            <input value={justification} onChange={(e) => setJustification(e.target.value)} />
          </label>
          {choices.map((c) => (
            <button
              type="button"
              className="chip"
              key={c.decision}
              disabled={!ready}
              onClick={() => void decide(c.decision)}
            >
              {c.label}
            </button>
          ))}
        </details>
      )}
    </li>
  )
}

export function Actions({
  actions,
  locked,
  onDecide,
}: {
  actions: ReportAction[]
  locked: boolean
  onDecide: Decide
}) {
  return (
    <ol className="steps">
      {actions.map((a) => (
        <Action key={a.action_id} action={a} locked={locked} onDecide={onDecide} />
      ))}
    </ol>
  )
}
