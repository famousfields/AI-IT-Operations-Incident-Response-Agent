"""The contract between the workflow and whatever produces a diagnosis (see app/agents)."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.errors import AnalysisError
from app.schemas import Diagnosis

__all__ = ["AgentRunResult", "AnalysisError", "AnalysisResult", "Analyzer"]


@dataclass
class AgentRunResult:
    agent: str
    status: str  # ok | failed | timeout | skipped
    provider: str | None = None
    model: str | None = None
    latency_ms: int | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    finding: dict[str, Any] | None = None
    error: str | None = None


@dataclass
class AnalysisResult:
    diagnosis: Diagnosis
    model: str
    input_tokens: int
    output_tokens: int
    agent_runs: list[AgentRunResult] = field(default_factory=list)
    # True when a specialist failed/timed out or the diagnosis came from the no-LLM fallback.
    degraded: bool = False


class Analyzer(Protocol):
    def diagnose(
        self, logs: str, service: str | None, past: Sequence[dict[str, str]] = ()
    ) -> AnalysisResult:
        """`past` holds the root cause and resolution of similar, resolved incidents."""
        ...
