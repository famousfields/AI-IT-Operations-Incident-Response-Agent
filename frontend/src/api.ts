// Types mirror backend/app/schemas.py.

export type Risk = 'safe' | 'caution' | 'destructive'
export type Confidence = 'low' | 'medium' | 'high'
export type Source = 'log' | 'error_report' | 'alert'

export interface RecommendedStep {
  description: string
  command: string | null
  risk: Risk
}

export type Severity = 'critical' | 'high' | 'medium' | 'low'

export interface LogGroup {
  title: string
  description: string
  lines: string[]
}

export type Approval = 'automatic' | 'required' | 'approved' | 'rejected' | 'prohibited'

export interface ReportAction extends RecommendedStep {
  action_id: string
  command_withheld: boolean
  approval: Approval
}

export interface Decision {
  action_id: string
  decision: 'approve' | 'reject'
  reviewer: string
  justification: string
  created_at: string
}

export type DecisionCreate = Pick<Decision, 'decision' | 'reviewer' | 'justification'>

export interface IncidentReport {
  incident_id: string
  severity: Severity
  affected_service: string
  root_cause: string
  log_description: string
  log_groups: LogGroup[]
  confidence: Confidence
  evidence: string[]
  recommended_actions: ReportAction[]
}

export type IncidentStatus = 'analyzed' | 'partial' | 'failed'
export type AgentStatus = 'ok' | 'failed' | 'timeout' | 'skipped'

export interface SpecialistFinding {
  relevant: boolean
  summary: string
  suspected_cause: string | null
  confidence: Confidence
  evidence: string[]
  recommended_steps: RecommendedStep[]
}

export interface AgentRun {
  agent: string
  attempt: number
  status: AgentStatus
  provider: string | null
  model: string | null
  latency_ms: number | null
  input_tokens: number | null
  output_tokens: number | null
  finding: SpecialistFinding | null
  error: string | null
}

export interface Incident {
  id: string
  source: Source
  service: string | null
  status: IncidentStatus
  report: IncidentReport | null
  decisions: Decision[]
  error: string | null
  warnings: string[]
  attempts: number
  model: string | null
  input_tokens: number | null
  output_tokens: number | null
  created_at: string
}

export interface IncidentDetail extends Incident {
  raw_logs: string
  agent_runs: AgentRun[]
}

export interface IncidentCreate {
  source: Source
  service: string | null
  logs: string
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(path, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...init?.headers },
    })
  } catch {
    throw new Error('Cannot reach the backend. Is it running on port 8000?')
  }
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    try {
      const body = await res.json()
      if (typeof body.detail === 'string') detail = body.detail
      else if (Array.isArray(body.detail)) detail = body.detail.map((d: { msg: string }) => d.msg).join('; ')
    } catch {
      /* non-JSON error body */
    }
    throw new Error(detail)
  }
  return res.json() as Promise<T>
}

export const api = {
  createIncident: (payload: IncidentCreate) =>
    request<IncidentDetail>('/api/v1/incidents', { method: 'POST', body: JSON.stringify(payload) }),
  listIncidents: () => request<Incident[]>('/api/v1/incidents'),
  getIncident: (id: string) => request<IncidentDetail>(`/api/v1/incidents/${id}`),
  retryIncident: (id: string) =>
    request<IncidentDetail>(`/api/v1/incidents/${id}/retry`, { method: 'POST' }),
  decideAction: (id: string, actionId: string, payload: DecisionCreate) =>
    request<IncidentDetail>(`/api/v1/incidents/${id}/actions/${actionId}/decision`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  health: () => request<{ status: string }>('/health'),
}
