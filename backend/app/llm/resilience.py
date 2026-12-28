import random
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from app.errors import CircuitOpenError, InvalidOutputError, LLMError
from app.llm.base import LLMClient, LLMResponse, T
from app.security import neutralize_delimiters


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay_s: float = 0.5
    max_delay_s: float = 8.0

    def delay(self, attempt: int, retry_after: float | None, rng: random.Random) -> float:
        backoff = rng.uniform(0, min(self.max_delay_s, self.base_delay_s * 2**attempt))
        if retry_after is not None:
            backoff = max(backoff, min(retry_after, self.max_delay_s))
        return backoff


class CircuitBreaker:
    """Opens after `failure_threshold` consecutive transport failures; after `reset_after_s`
    lets a single trial call through (half-open) and closes again on success."""

    def __init__(
        self,
        failure_threshold: int = 5,
        reset_after_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._threshold = failure_threshold
        self._reset_after = reset_after_s
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = 0
        self._opened_at: float | None = None

    def allow(self) -> bool:
        with self._lock:
            if self._opened_at is None:
                return True
            if self._clock() - self._opened_at >= self._reset_after:
                self._opened_at = self._clock()  # block other callers while the trial runs
                return True
            return False

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self._threshold:
                self._opened_at = self._clock()


class ResilientLLMClient:
    """One provider with retries (retryable errors only), a circuit breaker, and one repair
    call when the output fails schema validation."""

    def __init__(
        self,
        inner: LLMClient,
        policy: RetryPolicy,
        breaker: CircuitBreaker,
        *,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ):
        self.provider = inner.provider
        self._inner = inner
        self._policy = policy
        self._breaker = breaker
        self._sleep = sleep
        self._rng = rng or random.Random()

    def generate(
        self,
        system: str,
        user: str,
        schema: type[T],
        validate: Callable[[T], None] | None = None,
    ) -> LLMResponse[T]:
        try:
            return self._checked(system, user, schema, validate)
        except InvalidOutputError as exc:
            repair = (
                f"{user}\n\n<previous_output>\n{neutralize_delimiters(exc.raw_text or '')}\n</previous_output>\n"
                f"That output was rejected. {neutralize_delimiters(str(exc))}. "
                "Fix this and reply again with only output that matches the schema. "
                "Quote log lines exactly and state nothing the logs do not support."
            )
            return self._checked(system, repair, schema, validate)

    def _checked(
        self,
        system: str,
        user: str,
        schema: type[T],
        validate: Callable[[T], None] | None,
    ) -> LLMResponse[T]:
        response = self._call(system, user, schema)
        if validate:
            try:
                validate(response.parsed)
            except InvalidOutputError as exc:
                raise InvalidOutputError(
                    str(exc), provider=self.provider, raw_text=response.parsed.model_dump_json()
                ) from exc
        return response

    def _call(self, system: str, user: str, schema: type[T]) -> LLMResponse[T]:
        attempt = 0
        while True:
            if not self._breaker.allow():
                raise CircuitOpenError(self.provider)
            try:
                response = self._inner.generate(system, user, schema)
            except InvalidOutputError:
                self._breaker.record_success()
                raise
            except LLMError as exc:
                if not exc.retryable:
                    raise
                self._breaker.record_failure()
                attempt += 1
                if attempt >= self._policy.max_attempts:
                    raise
                self._sleep(self._policy.delay(attempt - 1, exc.retry_after, self._rng))
                continue
            self._breaker.record_success()
            return response


class FallbackLLMClient:
    """Tries providers in order; the first answer wins."""

    def __init__(self, clients: Sequence[LLMClient]):
        self._clients = list(clients)
        self.provider = "+".join(c.provider for c in self._clients)

    def generate(
        self,
        system: str,
        user: str,
        schema: type[T],
        validate: Callable[[T], None] | None = None,
    ) -> LLMResponse[T]:
        failures = []
        for client in self._clients:
            try:
                return client.generate(system, user, schema, validate)
            except LLMError as exc:
                failures.append(f"{exc.provider}: {exc}")
        raise LLMError("; ".join(failures), provider=self.provider, retryable=False)


class UnconfiguredClient:
    """Stands in when no provider has an API key, so the app still starts and the failure
    is recorded on the incident instead of crashing every request."""

    provider = "unconfigured"

    def __init__(self, message: str):
        self._message = message

    def generate(
        self,
        system: str,
        user: str,
        schema: type[T],
        validate: Callable[[T], None] | None = None,
    ) -> LLMResponse[T]:
        raise LLMError(self._message, provider=self.provider, retryable=False)
