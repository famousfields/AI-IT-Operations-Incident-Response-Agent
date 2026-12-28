import uuid
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.orchestrator import build_analyzer
from app.analysis import Analyzer
from app.config import get_settings
from app.db import Base, check_schema, engine, get_session
from app.errors import InvalidLogsError
from app.models import ActionDecision, Incident
from app.preprocess import LogPreprocessor
from app.schemas import DecisionCreate, IncidentCreate, IncidentDetail, IncidentRead
from app.security import is_suspicious
from app.workflow import retry_incident_workflow, run_incident_workflow


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Good enough for now; switch to Alembic migrations at the next schema change.
    Base.metadata.create_all(engine)
    check_schema(engine)
    yield


app = FastAPI(title="AI Incident Response Agent", version="0.2.0", lifespan=lifespan)


@lru_cache
def get_analyzer() -> Analyzer:
    return build_analyzer(get_settings())


@lru_cache
def get_preprocessor() -> LogPreprocessor:
    settings = get_settings()
    return LogPreprocessor(settings.analysis_max_chars, settings.injection_mode)


DbSession = Annotated[Session, Depends(get_session)]
AnalyzerDep = Annotated[Analyzer, Depends(get_analyzer)]
PreprocessorDep = Annotated[LogPreprocessor, Depends(get_preprocessor)]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/v1/incidents", response_model=IncidentDetail, status_code=status.HTTP_201_CREATED)
def create_incident(
    payload: IncidentCreate,
    db: DbSession,
    analyzer: AnalyzerDep,
    preprocessor: PreprocessorDep,
) -> Incident:
    if len(payload.logs) > get_settings().max_request_chars:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Logs are too large.")
    if payload.service and is_suspicious(payload.service):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "The service name looks like an instruction."
        )
    try:
        prepared = preprocessor.prepare(payload.logs)
    except InvalidLogsError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return run_incident_workflow(payload, prepared, analyzer, db)


@app.post("/api/v1/incidents/{incident_id}/retry", response_model=IncidentDetail)
def retry_incident(
    incident_id: uuid.UUID,
    db: DbSession,
    analyzer: AnalyzerDep,
    preprocessor: PreprocessorDep,
) -> Incident:
    incident = _get_or_404(db, incident_id)
    if incident.status == "analyzed" and IncidentRead.model_validate(incident).report:
        raise HTTPException(status.HTTP_409_CONFLICT, "Incident is already fully analyzed.")
    try:
        return retry_incident_workflow(incident, preprocessor, analyzer, db)
    except InvalidLogsError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@app.post(
    "/api/v1/incidents/{incident_id}/actions/{action_id}/decision", response_model=IncidentDetail
)
def decide_action(
    incident_id: uuid.UUID, action_id: str, payload: DecisionCreate, db: DbSession
) -> Incident:
    """Records a human decision. Approving reveals the command; nothing is executed."""
    incident = _get_or_404(db, incident_id)
    report = IncidentRead.model_validate(incident).report
    actions = report.recommended_actions if report else []
    action = next((a for a in actions if a.action_id == action_id), None)
    if action is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Action not found.")
    if action.approval in ("automatic", "prohibited"):
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"This action is {action.approval}; it can't be decided."
        )
    incident.decisions.append(ActionDecision(action_id=action_id, **payload.model_dump()))
    db.commit()
    db.refresh(incident)
    return incident


@app.get("/api/v1/incidents", response_model=list[IncidentRead])
def list_incidents(db: DbSession, limit: int = 50) -> list[Incident]:
    stmt = select(Incident).order_by(Incident.created_at.desc()).limit(min(limit, 200))
    return list(db.scalars(stmt))


@app.get("/api/v1/incidents/{incident_id}", response_model=IncidentDetail)
def get_incident(incident_id: uuid.UUID, db: DbSession) -> Incident:
    return _get_or_404(db, incident_id)


def _get_or_404(db: Session, incident_id: uuid.UUID) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found.")
    return incident
