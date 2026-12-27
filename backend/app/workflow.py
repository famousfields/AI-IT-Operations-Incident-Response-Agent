"""The incident workflow: prepared logs -> analyzer (lead + specialist agents) -> saved result.

Failed and partial analyses are saved too, so nothing is lost and they can be retried.
"""

from sqlalchemy.orm import Session

from app.analysis import AgentRunResult, AnalysisError, Analyzer
from app.models import AgentRun, Incident
from app.preprocess import LogPreprocessor, PreparedLogs, unverified_evidence
from app.schemas import IncidentCreate


def run_incident_workflow(
    payload: IncidentCreate, prepared: PreparedLogs, analyzer: Analyzer, db: Session
) -> Incident:
    incident = Incident(
        source=payload.source, service=payload.service, raw_logs=prepared.stored, attempts=1
    )
    _analyze(incident, prepared, analyzer)
    db.add(incident)
    db.commit()
    db.refresh(incident)
    return incident


def retry_incident_workflow(
    incident: Incident, preprocessor: LogPreprocessor, analyzer: Analyzer, db: Session
) -> Incident:
    incident.attempts += 1
    _analyze(incident, preprocessor.prepare(incident.raw_logs), analyzer)
    db.commit()
    db.refresh(incident)
    return incident


def _analyze(incident: Incident, prepared: PreparedLogs, analyzer: Analyzer) -> None:
    warnings = list(prepared.warnings)
    try:
        result = analyzer.diagnose(prepared.analyzed, incident.service)
    except AnalysisError as exc:
        _record_runs(incident, exc.runs)
        incident.status = "failed"
        incident.error = str(exc)
        incident.diagnosis = None
        incident.model = incident.input_tokens = incident.output_tokens = None
        incident.warnings = warnings
        return

    _record_runs(incident, result.agent_runs)
    unverified = unverified_evidence(result.diagnosis.evidence, prepared.analyzed)
    if unverified:
        warnings.append(
            f"{len(unverified)} evidence line(s) were not found verbatim in the logs; "
            "double-check them."
        )
    incident.warnings = warnings
    incident.diagnosis = result.diagnosis.model_dump()
    incident.model = result.model
    incident.input_tokens = result.input_tokens
    incident.output_tokens = result.output_tokens
    if result.degraded:
        incident.status = "partial"
        incident.error = "Partial analysis. " + "; ".join(
            f"{r.agent}: {r.status}" for r in result.agent_runs if r.status in ("failed", "timeout")
        )
    else:
        incident.status = "analyzed"
        incident.error = None


def _record_runs(incident: Incident, runs: list[AgentRunResult]) -> None:
    for r in runs:
        incident.agent_runs.append(
            AgentRun(
                attempt=incident.attempts,
                agent=r.agent,
                status=r.status,
                provider=r.provider,
                model=r.model,
                latency_ms=r.latency_ms,
                input_tokens=r.input_tokens or None,
                output_tokens=r.output_tokens or None,
                finding=r.finding,
                error=r.error,
            )
        )
