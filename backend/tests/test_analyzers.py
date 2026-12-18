from types import SimpleNamespace

import pytest
from google.genai import errors as genai_errors

from app.analysis import (
    AnalysisError,
    GeminiAnalyzer,
    UnconfiguredAnalyzer,
    build_analyzer,
)
from app.config import Settings
from app.schemas import Diagnosis, RecommendedStep

DIAGNOSIS = Diagnosis(
    summary="Pool exhausted.",
    probable_root_cause="DB connection pool exhausted.",
    confidence="high",
    evidence=["connection pool exhausted"],
    recommended_steps=[RecommendedStep(description="Check connections", risk="safe")],
)


def fake_response(*, parsed=DIAGNOSIS, finish="STOP", block_reason=None):
    return SimpleNamespace(
        parsed=parsed,
        prompt_feedback=SimpleNamespace(block_reason=block_reason) if block_reason else None,
        candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name=finish))],
        usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=50),
        model_version="gemini-test",
    )


class FakeClient:
    def __init__(self, response=None, error=None):
        self.models = SimpleNamespace(generate_content=self._generate)
        self._response, self._error = response, error
        self.kwargs = None

    def _generate(self, **kwargs):
        self.kwargs = kwargs
        if self._error:
            raise self._error
        return self._response


def analyzer(client):
    return GeminiAnalyzer(Settings(google_api_key="test"), client=client)


def test_gemini_success_maps_result_and_usage():
    client = FakeClient(fake_response())
    result = analyzer(client).diagnose("ERROR boom", "svc")

    assert result.diagnosis == DIAGNOSIS
    assert (result.model, result.input_tokens, result.output_tokens) == ("gemini-test", 100, 50)
    # logs are wrapped as data and the schema is requested
    assert "<logs>\nERROR boom\n</logs>" in client.kwargs["contents"]
    assert client.kwargs["config"].response_schema is Diagnosis


def test_gemini_truncated_output_is_an_error():
    with pytest.raises(AnalysisError, match="cut off"):
        analyzer(FakeClient(fake_response(finish="MAX_TOKENS"))).diagnose("x", None)


def test_gemini_blocked_prompt_is_an_error():
    with pytest.raises(AnalysisError, match="blocked"):
        analyzer(FakeClient(fake_response(block_reason="SAFETY"))).diagnose("x", None)


def test_gemini_unparseable_output_is_an_error():
    with pytest.raises(AnalysisError, match="structured"):
        analyzer(FakeClient(fake_response(parsed=None))).diagnose("x", None)


def test_gemini_rate_limit_message():
    err = genai_errors.ClientError(
        429, {"error": {"message": "quota", "status": "RESOURCE_EXHAUSTED"}}
    )
    with pytest.raises(AnalysisError, match="quota reached"):
        analyzer(FakeClient(error=err)).diagnose("x", None)


def test_missing_gemini_key_degrades_gracefully():
    built = build_analyzer(
        Settings(analysis_provider="gemini", google_api_key=None, _env_file=None)
    )
    assert isinstance(built, UnconfiguredAnalyzer)
    with pytest.raises(AnalysisError, match="GOOGLE_API_KEY"):
        built.diagnose("x", None)


def test_gemini_is_default_provider():
    assert Settings(_env_file=None).analysis_provider == "gemini"
