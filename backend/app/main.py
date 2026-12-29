import uuid
from collections.abc import Callable
from contextlib import asynccontextmanager
from functools import lru_cache, partial
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.orchestrator import build_analyzer
from app.analysis import Analyzer
from app.config import get_settings
from app.db import SessionLocal, engine, get_session, prepare_schema
from app.errors import InvalidLogsError
from app.jobs import JobRunner, RateLimiter, ThreadJobRunner
from app.knowledge import find_open_duplicate, find_similar
from app.models import ActionDecision, Incident
from app.preprocess import LogPreprocessor, PreparedLogs
from app.schemas import (
    ALLOWED_DECISIONS,
    SEVERITY_DEFINITIONS,
    DecisionCreate,
    IncidentCreate,
    IncidentDetail,
    IncidentRead,
    IncidentStatus,
    QueuedAction,
    ResolutionCreate,
    Severity,
    SimilarIncident,
)
from app.security import is_suspicious
from app.signature import error_signature
from app.workflow import (
    IN_PROGRESS,
    create_incident,
    queue_retry,
    record_event,
    record_recurrence,
    recover_interrupted,
    reopen,
    resolve,
    run_analysis,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    prepare_schema(engine)
    with SessionLocal() as db:
        recover_interrupted(db)
    yield
    get_runner().shutdown()


app = FastAPI(title="AI Incident Response Agent", version="0.2.0", lifespan=lifespan)


@lru_cache
def get_analyzer() -> Analyzer:
    return build_analyzer(get_settings())


@lru_cache
def get_preprocessor() -> LogPreprocessor:
    settings = get_settings()
    return LogPreprocessor(settings.analysis_max_chars, settings.injection_mode)


@lru_cache
def get_runner() -> ThreadJobRunner:
    return ThreadJobRunner(get_settings().analysis_workers)


@lru_cache
def get_rate_limiter() -> RateLimiter:
    return RateLimiter(get_settings().rate_limit_per_minute)


def get_session_factory() -> Callable[[], Session]:
    """Background jobs outlive the request, so they open their own session."""
    return SessionLocal


def enforce_rate_limit(
    request: Request, limiter: Annotated[RateLimiter, Depends(get_rate_limiter)]
) -> None:
    wait = limiter.retry_after(request.client.host if request.client else "unknown")
    if wait is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many requests. Try again in {wait} seconds.",
            headers={"Retry-After": str(wait)},
        )


DbSession = Annotated[Session, Depends(get_session)]
AnalyzerDep = Annotated[Analyzer, Depends(get_analyzer)]
PreprocessorDep = Annotated[LogPreprocessor, Depends(get_preprocessor)]
RunnerDep = Annotated[JobRunner, Depends(get_runner)]
SessionFactoryDep = Annotated[Callable[[], Session], Depends(get_session_factory)]


@app.get("/health")
def health(db: DbSession) -> dict[str, str]:
    try:
        db.execute(select(1))
    except SQLAlchemyError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The database is unreachable."
        ) from exc
    return {"status": "ok"}


@app.post(
    "/api/v1/incidents",
    response_model=IncidentDetail,
    status_code=status.HTTP_202_ACCEPTED,
    responses={200: {"model": IncidentDetail, "description": "Counted as a recurrence."}},
    dependencies=[Depends(enforce_rate_limit)],
)
def submit_incident(
    payload: IncidentCreate,
    response: Response,
    db: DbSession,
    analyzer: AnalyzerDep,
    preprocessor: PreprocessorDep,
    runner: RunnerDep,
    session_factory: SessionFactoryDep,
) -> Incident:
    """Queues the analysis. Poll GET /incidents/{id} until it is no longer in progress.

    If an open incident already has the same errors, returns that one with 200 instead.
    """
    if len(payload.logs) > get_settings().max_request_chars:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Logs are too large.")
    if payload.service and is_suspicious(payload.service):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "The service name looks like an instruction."
        )
    prepared = _prepare(preprocessor, payload.logs)
    _, fingerprint = error_signature(prepared.stored)
    window = get_settings().dedup_window_hours
    if duplicate := find_open_duplicate(fingerprint, payload.service, window, db):
        record_recurrence(duplicate, db)
        response.status_code = status.HTTP_200_OK
        return duplicate
    incident = create_incident(payload, prepared, db)
    runner.submit(partial(run_analysis, incident.id, prepared, analyzer, session_factory))
    db.refresh(incident)
    return incident


@app.post(
    "/api/v1/incidents/{incident_id}/retry",
    response_model=IncidentDetail,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(enforce_rate_limit)],
)
def retry_incident(
    incident_id: uuid.UUID,
    db: DbSession,
    analyzer: AnalyzerDep,
    preprocessor: PreprocessorDep,
    runner: RunnerDep,
    session_factory: SessionFactoryDep,
) -> Incident:
    incident = _get_or_404(db, incident_id)
    _require_open(incident)
    if incident.status == "analyzed" and IncidentRead.model_validate(incident).report:
        raise HTTPException(status.HTTP_409_CONFLICT, "Incident is already fully analyzed.")
    prepared = _prepare(preprocessor, incident.raw_logs)
    # A failed retry keeps the earlier diagnosis and its status.
    previous = incident.status
    if previous in IN_PROGRESS or not queue_retry(incident, db):
        raise HTTPException(status.HTTP_409_CONFLICT, "An analysis is already in progress.")
    runner.submit(partial(run_analysis, incident_id, prepared, analyzer, session_factory, previous))
    db.refresh(incident)
    return incident


@app.post(
    "/api/v1/incidents/{incident_id}/actions/{action_id}/decision", response_model=IncidentDetail
)
def decide_action(
    incident_id: uuid.UUID, action_id: str, payload: DecisionCreate, db: DbSession
) -> Incident:
    """Records a human decision. Approving reveals the command; nothing is executed."""
    incident = _get_or_404(db, incident_id)
    _require_open(incident)
    report = IncidentRead.model_validate(incident).report
    actions = report.recommended_actions if report else []
    action = next((a for a in actions if a.action_id == action_id), None)
    if action is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Action not found.")
    if payload.decision not in ALLOWED_DECISIONS.get(action.approval, ()):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Can't record '{payload.decision}' on an action whose status is '{action.approval}'.",
        )
    incident.decisions.append(ActionDecision(action_id=action_id, **payload.model_dump()))
    record_event(
        incident_id,
        f"action_{payload.decision}",
        db,
        payload.reviewer,
        action=action.description,
        justification=payload.justification,
    )
    db.commit()
    db.refresh(incident)
    return incident


@app.post("/api/v1/incidents/{incident_id}/resolve", response_model=IncidentDetail)
def resolve_incident(incident_id: uuid.UUID, payload: ResolutionCreate, db: DbSession) -> Incident:
    """The notes become reference material for similar incidents later."""
    incident = _get_or_404(db, incident_id)
    _require_open(incident)
    if incident.status in IN_PROGRESS:
        raise HTTPException(status.HTTP_409_CONFLICT, "Wait for the analysis to finish.")
    resolve(incident, payload.reviewer, payload.notes, db)
    return incident


@app.post("/api/v1/incidents/{incident_id}/reopen", response_model=IncidentDetail)
def reopen_incident(incident_id: uuid.UUID, payload: ResolutionCreate, db: DbSession) -> Incident:
    incident = _get_or_404(db, incident_id)
    if incident.resolved_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Incident is not resolved.")
    reopen(incident, payload.reviewer, payload.notes, db)
    return incident


@app.get("/api/v1/incidents/{incident_id}/similar", response_model=list[SimilarIncident])
def similar_incidents(incident_id: uuid.UUID, db: DbSession) -> list[SimilarIncident]:
    return find_similar(_get_or_404(db, incident_id), db)


@app.get("/api/v1/incidents", response_model=list[IncidentRead])
def list_incidents(
    db: DbSession,
    status: IncidentStatus | None = None,
    severity: Severity | None = None,
    service: str | None = None,
    resolved: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Incident]:
    """Most recently seen first, so a recurring incident moves back to the top."""
    stmt = select(Incident).order_by(Incident.last_seen_at.desc(), Incident.id)
    if status:
        stmt = stmt.where(Incident.status == status)
    if severity:
        stmt = stmt.where(Incident.severity == severity)
    if service:
        stmt = stmt.where(Incident.service == service)
    if resolved is not None:
        stmt = stmt.where(Incident.resolved_at.is_not(None) == resolved)
    return list(db.scalars(stmt.limit(limit).offset(offset)))


@app.get("/api/v1/actions", response_model=list[QueuedAction])
def list_actions(
    db: DbSession, approval: Literal["required", "approved"] = "required"
) -> list[QueuedAction]:
    """Actions waiting for a decision (or, once approved, for someone to carry them out).

    Covers the 200 most recently seen open incidents. Destructive actions come first.
    """
    stmt = (
        select(Incident)
        .where(
            Incident.resolved_at.is_(None),
            Incident.severity.is_not(None),
            Incident.status.not_in(IN_PROGRESS),
        )
        .order_by(Incident.last_seen_at.desc())
        .limit(200)
    )
    queue = []
    for incident in db.scalars(stmt):
        report = IncidentRead.model_validate(incident).report
        queue += [
            QueuedAction(
                incident_id=incident.id,
                service=report.affected_service,
                severity=report.severity,
                incident_created_at=incident.created_at,
                action=action,
            )
            for action in (report.recommended_actions if report else [])
            if action.approval == approval
        ]
    severities = list(SEVERITY_DEFINITIONS)
    queue.sort(key=lambda q: (q.action.risk != "destructive", severities.index(q.severity)))
    return queue


@app.get("/api/v1/incidents/{incident_id}", response_model=IncidentDetail)
def get_incident(incident_id: uuid.UUID, db: DbSession) -> Incident:
    return _get_or_404(db, incident_id)


def _get_or_404(db: Session, incident_id: uuid.UUID) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found.")
    return incident


def _require_open(incident: Incident) -> None:
    if incident.resolved_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Incident is resolved. Reopen it first.")


def _prepare(preprocessor: LogPreprocessor, logs: str) -> PreparedLogs:
    try:
        return preprocessor.prepare(logs)
    except InvalidLogsError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
