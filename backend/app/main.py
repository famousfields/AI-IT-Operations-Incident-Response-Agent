import uuid
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis import Analyzer, build_analyzer
from app.config import get_settings
from app.db import Base, engine, get_session
from app.models import Incident
from app.schemas import IncidentCreate, IncidentDetail, IncidentRead
from app.workflow import run_incident_workflow


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Good enough for the starter; switch to Alembic migrations once the schema grows.
    Base.metadata.create_all(engine)
    yield


app = FastAPI(title="AI Incident Response Agent", version="0.1.0", lifespan=lifespan)


@lru_cache
def get_analyzer() -> Analyzer:
    return build_analyzer(get_settings())


DbSession = Annotated[Session, Depends(get_session)]
AnalyzerDep = Annotated[Analyzer, Depends(get_analyzer)]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/v1/incidents", response_model=IncidentDetail, status_code=status.HTTP_201_CREATED)
def create_incident(
    payload: IncidentCreate,
    db: DbSession,
    analyzer: AnalyzerDep,
) -> Incident:
    if len(payload.logs) > get_settings().max_log_chars:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Logs are too large.")
    return run_incident_workflow(payload, analyzer, db)


@app.get("/api/v1/incidents", response_model=list[IncidentRead])
def list_incidents(db: DbSession, limit: int = 50) -> list[Incident]:
    stmt = select(Incident).order_by(Incident.created_at.desc()).limit(min(limit, 200))
    return list(db.scalars(stmt))


@app.get("/api/v1/incidents/{incident_id}", response_model=IncidentDetail)
def get_incident(incident_id: uuid.UUID, db: DbSession) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found.")
    return incident
