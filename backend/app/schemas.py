import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# ---- Claude output (structured outputs schema) ----


class RecommendedStep(BaseModel):
    description: str
    command: str | None = Field(
        default=None, description="Suggested command. Never executed automatically."
    )
    risk: Literal["safe", "caution", "destructive"]


class Diagnosis(BaseModel):
    summary: str
    probable_root_cause: str
    confidence: Literal["low", "medium", "high"]
    evidence: list[str] = Field(description="Exact log lines that support the diagnosis.")
    recommended_steps: list[RecommendedStep]


# ---- API ----


class IncidentCreate(BaseModel):
    source: Literal["log", "error_report", "alert"] = "log"
    service: str | None = None
    logs: str = Field(min_length=1)


class IncidentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source: str
    service: str | None
    status: str
    diagnosis: Diagnosis | None
    error: str | None
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    created_at: datetime


class IncidentDetail(IncidentRead):
    raw_logs: str
