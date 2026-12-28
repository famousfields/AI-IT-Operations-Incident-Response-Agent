import threading
from collections.abc import Callable

from app.llm.base import LLMResponse
from app.schemas import Diagnosis, LogGroup, RecommendedStep, SpecialistFinding

DIAGNOSIS = Diagnosis(
    severity="high",
    affected_service="unknown",
    root_cause="DB connection pool exhausted.",
    log_description="Pool exhausted.",
    log_groups=[
        LogGroup(title="Pool", description="Pool errors.", lines=["connection pool exhausted"])
    ],
    confidence="high",
    evidence=["connection pool exhausted"],
    recommended_actions=[RecommendedStep(description="Check connections", risk="safe")],
)


def finding(summary: str = "Pool saturated.", *, relevant: bool = True, confidence="medium"):
    return SpecialistFinding(
        relevant=relevant,
        summary=summary,
        suspected_cause=f"cause: {summary}" if relevant else None,
        confidence=confidence,
        evidence=["connection pool exhausted"] if relevant else [],
        recommended_steps=[RecommendedStep(description=f"Inspect: {summary}", risk="safe")]
        if relevant
        else [],
    )


class FakeLLM:
    """`handler(system, user, schema)` returns a parsed model or an exception (raised)."""

    def __init__(self, handler: Callable, provider: str = "fake"):
        self.provider = provider
        self._handler = handler
        self._lock = threading.Lock()
        self.calls: list[tuple[str, str, type]] = []

    def generate(self, system, user, schema, validate=None):
        with self._lock:
            self.calls.append((system, user, schema))
        result = self._handler(system, user, schema)
        if isinstance(result, BaseException):
            raise result
        if validate:
            validate(result)
        return LLMResponse(
            parsed=result,
            model=f"{self.provider}-model",
            provider=self.provider,
            input_tokens=10,
            output_tokens=5,
        )
