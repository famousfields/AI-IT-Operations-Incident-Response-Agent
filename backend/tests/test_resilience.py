import random

import pytest

from app.config import Settings
from app.errors import CircuitOpenError, InvalidOutputError, LLMError
from app.llm.factory import build_llm_client
from app.llm.resilience import (
    CircuitBreaker,
    FallbackLLMClient,
    ResilientLLMClient,
    RetryPolicy,
    UnconfiguredClient,
)
from app.schemas import Diagnosis
from tests.fakes import DIAGNOSIS, FakeLLM


def scripted(*results, provider="fake"):
    queue = list(results)
    return FakeLLM(lambda *_: queue.pop(0), provider=provider)


def transient(retry_after=None):
    return LLMError("overloaded", provider="fake", retryable=True, retry_after=retry_after)


def resilient(inner, *, policy=None, breaker=None, sleeps=None):
    return ResilientLLMClient(
        inner,
        policy or RetryPolicy(),
        breaker or CircuitBreaker(failure_threshold=100),
        sleep=(sleeps.append if sleeps is not None else lambda _: None),
        rng=random.Random(0),
    )


def test_retries_transient_errors_then_succeeds():
    inner = scripted(transient(), transient(), DIAGNOSIS)
    sleeps: list[float] = []
    result = resilient(inner, sleeps=sleeps).generate("s", "u", Diagnosis)
    assert result.parsed == DIAGNOSIS
    assert len(inner.calls) == 3
    assert len(sleeps) == 2 and all(0 <= s <= 8.0 for s in sleeps)


def test_gives_up_after_max_attempts():
    inner = scripted(transient(), transient(), transient())
    with pytest.raises(LLMError):
        resilient(inner).generate("s", "u", Diagnosis)
    assert len(inner.calls) == 3


def test_non_retryable_error_is_not_retried():
    inner = scripted(LLMError("bad request", provider="fake", retryable=False))
    with pytest.raises(LLMError):
        resilient(inner).generate("s", "u", Diagnosis)
    assert len(inner.calls) == 1


def test_retry_after_sets_minimum_delay_capped_at_max():
    sleeps: list[float] = []
    policy = RetryPolicy(max_delay_s=5.0)
    resilient(scripted(transient(retry_after=3), DIAGNOSIS), policy=policy, sleeps=sleeps).generate(
        "s", "u", Diagnosis
    )
    resilient(
        scripted(transient(retry_after=60), DIAGNOSIS), policy=policy, sleeps=sleeps
    ).generate("s", "u", Diagnosis)
    assert sleeps[0] >= 3 and sleeps[1] == 5.0


def test_invalid_output_gets_exactly_one_repair_call():
    bad = InvalidOutputError("schema mismatch", provider="fake", raw_text='{"oops": 1}')
    inner = scripted(bad, DIAGNOSIS)
    assert resilient(inner).generate("s", "u", Diagnosis).parsed == DIAGNOSIS
    repair_user = inner.calls[1][1]
    assert repair_user.startswith('u\n\n<previous_output>\n{"oops": 1}')

    with pytest.raises(InvalidOutputError):
        resilient(scripted(bad, bad)).generate("s", "u", Diagnosis)


def test_circuit_breaker_opens_and_half_opens():
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=2, reset_after_s=30, clock=lambda: now[0])
    inner = scripted(transient(), transient(), transient(), DIAGNOSIS)
    client = resilient(inner, policy=RetryPolicy(max_attempts=1), breaker=breaker)

    for _ in range(2):
        with pytest.raises(LLMError):
            client.generate("s", "u", Diagnosis)
    with pytest.raises(CircuitOpenError):
        client.generate("s", "u", Diagnosis)
    assert len(inner.calls) == 2

    now[0] = 31  # half-open: one trial; it fails, so the breaker re-opens
    with pytest.raises(LLMError):
        client.generate("s", "u", Diagnosis)
    with pytest.raises(CircuitOpenError):
        client.generate("s", "u", Diagnosis)

    now[0] = 62  # trial succeeds -> closed
    assert client.generate("s", "u", Diagnosis).parsed == DIAGNOSIS
    assert breaker.allow()


def test_fallback_uses_next_provider():
    primary = scripted(LLMError("quota", provider="gemini", retryable=False), provider="gemini")
    secondary = scripted(DIAGNOSIS, provider="claude")
    result = FallbackLLMClient([primary, secondary]).generate("s", "u", Diagnosis)
    assert result.provider == "claude"


def test_fallback_primary_success_skips_secondary():
    secondary = scripted(provider="claude")
    FallbackLLMClient([scripted(DIAGNOSIS, provider="gemini"), secondary]).generate(
        "s", "u", Diagnosis
    )
    assert secondary.calls == []


def test_fallback_all_fail_reports_every_reason():
    clients = [
        scripted(LLMError("quota", provider="gemini", retryable=False), provider="gemini"),
        scripted(LLMError("down", provider="claude", retryable=True), provider="claude"),
    ]
    with pytest.raises(LLMError, match="gemini: quota; claude: down"):
        FallbackLLMClient(clients).generate("s", "u", Diagnosis)


def test_factory_orders_and_skips_unconfigured_providers():
    settings = Settings(
        analysis_provider="gemini",
        fallback_providers="claude, gemini",
        google_api_key=None,
        anthropic_api_key="k",
        _env_file=None,
    )
    assert settings.provider_order == ["gemini", "claude"]
    client = build_llm_client(settings)
    assert isinstance(client, FallbackLLMClient) and client.provider == "claude"


def test_factory_without_any_key_degrades_gracefully(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    client = build_llm_client(Settings(google_api_key=None, _env_file=None))
    assert isinstance(client, UnconfiguredClient)
    with pytest.raises(LLMError, match="GOOGLE_API_KEY"):
        client.generate("s", "u", Diagnosis)


def test_unknown_fallback_provider_rejected():
    with pytest.raises(ValueError, match="unknown provider"):
        Settings(fallback_providers="openai", _env_file=None)


def test_gemini_is_default_provider():
    assert Settings(_env_file=None).analysis_provider == "gemini"
