import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    computed_field,
    field_validator,
)

from app.security import action_id, classify_action

Confidence = Literal["low", "medium", "high"]
Severity = Literal["critical", "high", "medium", "low"]

SEVERITY_DEFINITIONS: dict[Severity, str] = {
    "critical": "A service or its core function is down, data is being lost, "
    "or a security breach is in progress.",
    "high": "A major function is failing or badly degraded for many requests, "
    "without a full outage.",
    "medium": "Degradation is limited or intermittent, has a workaround, or recovers by itself.",
    "low": "No user impact; warnings or noise worth tracking.",
}
SEVERITY_GUIDE = "\n".join(f"- {level}: {text}" for level, text in SEVERITY_DEFINITIONS.items())

# ---- LLM output (structured outputs schemas) ----


class RecommendedStep(BaseModel):
    description: str
    command: str | None = Field(
        default=None, description="Suggested command. Never executed automatically."
    )
    risk: Literal["safe", "caution", "destructive"]


class LogGroup(BaseModel):
    title: str = Field(description="Short name for what these lines have in common.")
    description: str = Field(description="One or two sentences on what the group shows.")
    lines: list[str] = Field(description="Up to 5 representative lines, copied exactly.")


class Diagnosis(BaseModel):
    """What the model writes. The API serves it as an IncidentReport."""

    severity: Severity = Field(description=f"Exactly one of:\n{SEVERITY_GUIDE}")
    affected_service: str = Field(
        min_length=1,
        description="The given service name; if none was given, the one named in the logs, "
        'else "unknown".',
    )
    root_cause: str = Field(min_length=1, description="The most probable root cause.")
    log_description: str = Field(
        min_length=1,
        description="Detailed but concise account of what the logs show, in 3 to 6 sentences.",
    )
    log_groups: list[LogGroup] = Field(description="Related log lines, grouped. At most 6.")
    confidence: Confidence
    evidence: list[str] = Field(description="Exact log lines that support the diagnosis.")
    recommended_actions: list[RecommendedStep]


Approval = Literal["automatic", "required", "approved", "rejected", "prohibited"]


class ReportAction(BaseModel):
    """A recommended step after the app's own policy has been applied to it."""

    action_id: str
    description: str
    command: str | None = Field(description="Null until approved, and always if prohibited.")
    command_withheld: bool
    risk: Literal["safe", "caution", "destructive"]
    approval: Approval


class IncidentReport(Diagnosis):
    """The published report. Its JSON schema is docs/incident_report.schema.json."""

    model_config = ConfigDict(extra="forbid")

    incident_id: uuid.UUID
    recommended_actions: list[ReportAction]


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
    service: str | None = Field(default=None, max_length=128)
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

    @field_validator("finding")
    @classmethod
    def _gate_commands(cls, finding: SpecialistFinding | None) -> SpecialistFinding | None:
        """Specialist steps can't be approved, so only read-only commands are shown."""
        if finding is None:
            return None
        steps = [
            s
            if classify_action(s.description, s.command, s.risk) == "automatic"
            else s.model_copy(update={"command": None})
            for s in finding.recommended_steps
        ]
        return finding.model_copy(update={"recommended_steps": steps})


class DecisionCreate(BaseModel):
    decision: Literal["approve", "reject"]
    reviewer: str = Field(min_length=1, max_length=100)
    justification: str = Field(min_length=10, max_length=1000)


class DecisionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    action_id: str
    decision: Literal["approve", "reject"]
    reviewer: str
    justification: str
    created_at: datetime


class IncidentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source: str
    service: str | None
    status: IncidentStatus
    diagnosis: dict[str, Any] | None = Field(exclude=True)
    error: str | None
    warnings: list[str]
    attempts: int
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    created_at: datetime
    decisions: list[DecisionRead]

    @computed_field
    @property
    def report(self) -> IncidentReport | None:
        """None when there is no diagnosis, or it predates the report schema."""
        if not self.diagnosis:
            return None
        try:
            diagnosis = Diagnosis.model_validate(self.diagnosis)
        except ValidationError:
            return None
        latest = {d.action_id: d.decision for d in self.decisions}
        actions = [self._gate(step, latest) for step in diagnosis.recommended_actions]
        return IncidentReport(
            **diagnosis.model_dump(exclude={"recommended_actions"}),
            incident_id=self.id,
            recommended_actions=actions,
        )

    def _gate(self, step: RecommendedStep, decisions: dict[str, str]) -> ReportAction:
        attempt = self.diagnosis.get("analysis_attempt", 1)
        key = action_id(self.id, attempt, step.description, step.command)
        approval = classify_action(step.description, step.command, step.risk)
        if approval == "required" and key in decisions:
            approval = "approved" if decisions[key] == "approve" else "rejected"
        show = approval in ("automatic", "approved")
        return ReportAction(
            action_id=key,
            description=step.description,
            command=step.command if show else None,
            command_withheld=bool(step.command) and not show,
            risk=step.risk,
            approval=approval,
        )


class IncidentDetail(IncidentRead):
    raw_logs: str
    agent_runs: list[AgentRunRead]
