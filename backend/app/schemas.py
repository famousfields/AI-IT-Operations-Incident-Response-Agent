import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Confidence = Literal["low", "medium", "high"]

# ---- LLM output (structured outputs schemas) ----


class RecommendedStep(BaseModel):
    description: str
    command: str | None = Field(
        default=None, description="Suggested command. Never executed automatically."
    )
    risk: Literal["safe", "caution", "destructive"]


class Diagnosis(BaseModel):
    summary: str
    probable_root_cause: str
    confidence: Confidence
    evidence: list[str] = Field(description="Exact log lines that support the diagnosis.")
    recommended_steps: list[RecommendedStep]


class SpecialistFinding(BaseModel):
    relevant: bool = Field(
        description="False if the logs show nothing in this specialist's domain."
    )
    summary: str
    suspected_cause: str | None = None
    confidence: Confidence
    evidence: list[str] = Field(description="Exact log lines that support the finding.")
    recommended_steps: list[RecommendedStep]


# ---- API ----

IncidentStatus = Literal["analyzed", "partial", "failed"]
AgentStatus = Literal["ok", "failed", "timeout", "skipped"]


class IncidentCreate(BaseModel):
    source: Literal["log", "error_report", "alert"] = "log"
    service: str | None = None
    logs: str = Field(min_length=1)


class AgentRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    agent: str
    attempt: int
    status: AgentStatus
    provider: str | None
    model: str | None
    latency_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    finding: SpecialistFinding | None
    error: str | None


class IncidentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source: str
    service: str | None
    status: IncidentStatus
    diagnosis: Diagnosis | None
    error: str | None
    warnings: list[str]
    attempts: int
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    created_at: datetime


class IncidentDetail(IncidentRead):
    raw_logs: str
    agent_runs: list[AgentRunRead]
