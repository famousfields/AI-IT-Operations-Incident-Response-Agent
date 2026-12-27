from app.config import Settings
from app.errors import LLMError
from app.llm.base import LLMClient
from app.llm.claude import ClaudeClient
from app.llm.gemini import GeminiClient
from app.llm.resilience import (
    CircuitBreaker,
    FallbackLLMClient,
    ResilientLLMClient,
    RetryPolicy,
    UnconfiguredClient,
)

_PROVIDERS = {"gemini": GeminiClient, "claude": ClaudeClient}


def build_llm_client(settings: Settings) -> LLMClient:
    policy = RetryPolicy(
        max_attempts=settings.llm_max_attempts,
        base_delay_s=settings.llm_retry_base_delay_s,
        max_delay_s=settings.llm_retry_max_delay_s,
    )
    clients: list[LLMClient] = []
    problems: list[str] = []
    for name in settings.provider_order:
        try:
            inner = _PROVIDERS[name](settings)
        except LLMError as exc:
            problems.append(str(exc))
            continue
        breaker = CircuitBreaker(settings.circuit_failure_threshold, settings.circuit_reset_s)
        clients.append(ResilientLLMClient(inner, policy, breaker))
    if not clients:
        return UnconfiguredClient(" ".join(problems))
    return FallbackLLMClient(clients)
