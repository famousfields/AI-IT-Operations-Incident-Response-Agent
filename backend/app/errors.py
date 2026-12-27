from typing import Any


class AnalysisError(Exception):
    """The diagnosis could not be produced. `runs` holds any agent runs completed before failing."""

    def __init__(self, message: str, runs: list[Any] | None = None):
        super().__init__(message)
        self.runs = runs or []


class LLMError(AnalysisError):
    def __init__(
        self,
        message: str,
        *,
        provider: str,
        retryable: bool,
        retry_after: float | None = None,
    ):
        super().__init__(message)
        self.provider = provider
        self.retryable = retryable
        self.retry_after = retry_after


class InvalidOutputError(LLMError):
    """The provider answered, but not with output matching the requested schema."""

    def __init__(self, message: str, *, provider: str, raw_text: str | None = None):
        super().__init__(message, provider=provider, retryable=False)
        self.raw_text = raw_text


class CircuitOpenError(LLMError):
    def __init__(self, provider: str):
        super().__init__(
            "temporarily skipped after repeated failures (circuit open)",
            provider=provider,
            retryable=False,
        )


class InvalidLogsError(ValueError):
    """The submitted logs cannot be analyzed (binary, empty after cleanup, ...)."""
