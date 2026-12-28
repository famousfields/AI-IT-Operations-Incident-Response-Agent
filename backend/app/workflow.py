"""The incident workflow: prepared logs -> analyzer (lead + specialist agents) -> saved result.

Failed and partial analyses are saved too, so nothing is lost and they can be retried.
"""

from sqlalchemy.orm import Session

from app.analysis import AgentRunResult, AnalysisError, Analyzer
from app.errors import InvalidOutputError
from app.models import AgentRun, Incident
from app.preprocess import LogPreprocessor, PreparedLogs
from app.schemas import Diagnosis, IncidentCreate
from app.security import screen_output
from app.validation import validate_output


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
        _record_failure(incident, str(exc), warnings)
        return

    _record_runs(incident, result.agent_runs)
    # The required gate: nothing is saved as a report unless it passes, whatever produced it.
    try:
        validate_output(result.diagnosis, logs=prepared.analyzed, service=incident.service)
    except InvalidOutputError as exc:
        _record_runs(incident, [AgentRunResult("validation", "failed", error=str(exc))])
        _record_failure(incident, str(exc), warnings)
        return
    screened, flagged = screen_output(result.diagnosis.model_dump())
    diagnosis = Diagnosis.model_validate(screened)
    if flagged:
        warnings.append(f"Removed secrets or injected instructions from {flagged} output field(s).")
    if incident.service:
        diagnosis = diagnosis.model_copy(update={"affected_service": incident.service})
    incident.warnings = warnings
    incident.diagnosis = diagnosis.model_dump() | {"analysis_attempt": incident.attempts}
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


def _record_failure(incident: Incident, error: str, warnings: list[str]) -> None:
    incident.error = error
    # A failed retry keeps the earlier diagnosis and its status.
    if incident.diagnosis is None:
        incident.status = "failed"
        incident.warnings = warnings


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
