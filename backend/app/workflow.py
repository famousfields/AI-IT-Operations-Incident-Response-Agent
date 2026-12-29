"""The incident workflow: a request queues an incident, then a background job analyzes it.

Failed and partial analyses are saved too, so nothing is lost and they can be retried.
"""

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.analysis import AgentRunResult, AnalysisError, Analyzer
from app.errors import InvalidOutputError
from app.knowledge import find_similar, lessons
from app.models import AgentRun, AuditEvent, Incident
from app.preprocess import PreparedLogs
from app.schemas import Diagnosis, IncidentCreate
from app.security import redact, screen_output
from app.signature import error_signature
from app.validation import validate_output

logger = logging.getLogger(__name__)

IN_PROGRESS = ("queued", "analyzing")


def record_event(
    incident_id: uuid.UUID, event: str, db: Session, actor: str = "system", **details: Any
) -> None:
    """Add to the audit log. Saved by the caller's commit, together with the change itself."""
    db.add(AuditEvent(incident_id=incident_id, event=event, actor=actor, details=details))


def create_incident(payload: IncidentCreate, prepared: PreparedLogs, db: Session) -> Incident:
    signature, fingerprint = error_signature(prepared.stored)
    incident = Incident(
        id=uuid.uuid4(),
        source=payload.source,
        service=payload.service,
        raw_logs=prepared.stored,
        status="queued",
        warnings=prepared.warnings,
        attempts=1,
        error_signature=signature,
        fingerprint=fingerprint,
    )
    db.add(incident)
    db.flush()
    record_event(incident.id, "submitted", db)
    db.commit()
    return incident


def record_recurrence(incident: Incident, db: Session) -> None:
    incident.occurrences = Incident.occurrences + 1
    incident.last_seen_at = datetime.now(UTC)
    record_event(incident.id, "seen_again", db)
    db.commit()
    db.refresh(incident)


def resolve(incident: Incident, reviewer: str, notes: str, db: Session) -> None:
    notes, _ = redact(notes)
    incident.resolved_at = datetime.now(UTC)
    incident.resolved_by = reviewer
    incident.resolution_notes = notes
    record_event(incident.id, "resolved", db, reviewer, notes=notes)
    db.commit()


def reopen(incident: Incident, reviewer: str, notes: str, db: Session) -> None:
    """The earlier resolution didn't hold, so it stops being offered as a lesson."""
    incident.resolved_at = incident.resolved_by = incident.resolution_notes = None
    record_event(incident.id, "reopened", db, reviewer, notes=redact(notes)[0])
    db.commit()


def queue_retry(incident: Incident, db: Session) -> bool:
    """False if an analysis is already queued or running, even one started a moment ago."""
    result = db.execute(
        update(Incident)
        .where(Incident.id == incident.id, Incident.status.not_in(IN_PROGRESS))
        .values(status="queued", attempts=Incident.attempts + 1)
    )
    if result.rowcount == 1:
        record_event(incident.id, "retry_requested", db)
    db.commit()
    db.refresh(incident)
    return result.rowcount == 1


def run_analysis(
    incident_id: uuid.UUID,
    prepared: PreparedLogs,
    analyzer: Analyzer,
    session_factory: Callable[[], Session],
    status_on_failure: str = "failed",
) -> None:
    """The background job. It must always leave the incident in a finished status."""
    with session_factory() as db:
        incident = db.get(Incident, incident_id)
        if incident is None:
            return
        incident.status = "analyzing"
        past = lessons(find_similar(incident, db))
        # Committing also releases the connection for the duration of the LLM calls.
        db.commit()
        try:
            _analyze(incident, prepared, analyzer, past, status_on_failure)
            _record_finish(incident, db)
            db.commit()
        except Exception:
            logger.exception("Analysis of incident %s crashed", incident_id)
            db.rollback()
            _record_failure(incident, "Internal error during analysis.", status_on_failure)
            _record_finish(incident, db)
            db.commit()


def _record_finish(incident: Incident, db: Session) -> None:
    record_event(
        incident.id,
        "analysis_finished",
        db,
        attempt=incident.attempts,
        status=incident.status,
        error=incident.error,
    )


def recover_interrupted(db: Session) -> int:
    """At startup no job is running, so anything still in progress was cut off by a restart."""
    interrupted = db.scalars(select(Incident).where(Incident.status.in_(IN_PROGRESS))).all()
    for incident in interrupted:
        _record_failure(
            incident,
            "The analysis was interrupted by a restart. Retry it.",
            "partial" if incident.diagnosis else "failed",
        )
        _record_finish(incident, db)
    db.commit()
    return len(interrupted)


def _analyze(
    incident: Incident,
    prepared: PreparedLogs,
    analyzer: Analyzer,
    past: list[dict[str, str]],
    status_on_failure: str,
) -> None:
    warnings = list(prepared.warnings)
    try:
        result = analyzer.diagnose(prepared.analyzed, incident.service, past)
    except AnalysisError as exc:
        _record_runs(incident, exc.runs)
        _record_failure(incident, str(exc), status_on_failure)
        return

    _record_runs(incident, result.agent_runs)
    # The required gate: nothing is saved as a report unless it passes, whatever produced it.
    try:
        validate_output(result.diagnosis, logs=prepared.analyzed, service=incident.service)
    except InvalidOutputError as exc:
        _record_runs(incident, [AgentRunResult("validation", "failed", error=str(exc))])
        _record_failure(incident, str(exc), status_on_failure)
        return
    screened, flagged = screen_output(result.diagnosis.model_dump())
    diagnosis = Diagnosis.model_validate(screened)
    if flagged:
        warnings.append(f"Removed secrets or injected instructions from {flagged} output field(s).")
    if incident.service:
        diagnosis = diagnosis.model_copy(update={"affected_service": incident.service})
    incident.warnings = warnings
    incident.diagnosis = diagnosis.model_dump() | {"analysis_attempt": incident.attempts}
    incident.severity = diagnosis.severity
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


def _record_failure(incident: Incident, error: str, status: str) -> None:
    incident.error = error
    incident.status = status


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
