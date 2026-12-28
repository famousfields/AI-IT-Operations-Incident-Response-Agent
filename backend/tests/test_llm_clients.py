from types import SimpleNamespace

import anthropic
import httpx
import pytest
from google.genai import errors as genai_errors
from pydantic import ValidationError

from app.config import Settings
from app.errors import InvalidOutputError, LLMError
from app.llm.claude import ClaudeClient
from app.llm.gemini import GeminiClient
from app.schemas import Diagnosis
from tests.fakes import DIAGNOSIS

# ---- Gemini ----


def gemini_response(*, parsed=DIAGNOSIS, finish="STOP", block_reason=None, text=None):
    return SimpleNamespace(
        parsed=parsed,
        text=text,
        prompt_feedback=SimpleNamespace(block_reason=block_reason) if block_reason else None,
        candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name=finish))],
        usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=50),
        model_version="gemini-test",
    )


class FakeGenai:
    def __init__(self, response=None, error=None):
        self.models = SimpleNamespace(generate_content=self._generate)
        self._response, self._error = response, error
        self.kwargs = None

    def _generate(self, **kwargs):
        self.kwargs = kwargs
        if self._error:
            raise self._error
        return self._response


def gemini(client):
    return GeminiClient(Settings(google_api_key="test", _env_file=None), client=client)


def test_gemini_success_maps_result_and_usage():
    client = FakeGenai(gemini_response())
    result = gemini(client).generate("sys", "<logs>\nERROR boom\n</logs>", Diagnosis)

    assert result.parsed == DIAGNOSIS
    assert (result.model, result.provider) == ("gemini-test", "gemini")
    assert (result.input_tokens, result.output_tokens) == (100, 50)
    assert client.kwargs["contents"] == "<logs>\nERROR boom\n</logs>"
    assert client.kwargs["config"].response_schema is Diagnosis
    assert client.kwargs["config"].system_instruction == "sys"


@pytest.mark.parametrize(
    ("response", "match"),
    [
        (gemini_response(finish="MAX_TOKENS"), "cut off"),
        (gemini_response(block_reason="SAFETY"), "blocked"),
        (gemini_response(finish="SAFETY"), "declined"),
    ],
)
def test_gemini_terminal_errors_are_not_retryable(response, match):
    with pytest.raises(LLMError, match=match) as exc:
        gemini(FakeGenai(response)).generate("s", "u", Diagnosis)
    assert exc.value.retryable is False


def test_gemini_repairs_fenced_json_locally():
    text = f"```json\n{DIAGNOSIS.model_dump_json()}\n```"
    result = gemini(FakeGenai(gemini_response(parsed=None, text=text))).generate(
        "s", "u", Diagnosis
    )
    assert result.parsed == DIAGNOSIS


def test_gemini_garbage_output_is_invalid_output():
    with pytest.raises(InvalidOutputError) as exc:
        gemini(FakeGenai(gemini_response(parsed=None, text="not json"))).generate(
            "s", "u", Diagnosis
        )
    assert exc.value.raw_text == "not json"


@pytest.mark.parametrize(("code", "retryable"), [(429, True), (503, True), (400, False)])
def test_gemini_api_errors_classified(code, retryable):
    cls = genai_errors.ClientError if code < 500 else genai_errors.ServerError
    err = cls(code, {"error": {"message": "boom", "status": "X"}})
    with pytest.raises(LLMError) as exc:
        gemini(FakeGenai(error=err)).generate("s", "u", Diagnosis)
    assert exc.value.retryable is retryable


def test_gemini_network_error_is_retryable():
    with pytest.raises(LLMError) as exc:
        gemini(FakeGenai(error=httpx.ConnectTimeout("slow"))).generate("s", "u", Diagnosis)
    assert exc.value.retryable is True


def test_gemini_without_key_raises():
    with pytest.raises(LLMError, match="GOOGLE_API_KEY"):
        GeminiClient(Settings(google_api_key=None, _env_file=None))


# ---- Claude ----

REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def claude_response(*, parsed=DIAGNOSIS, stop="end_turn"):
    return SimpleNamespace(
        parsed_output=parsed,
        stop_reason=stop,
        content=[SimpleNamespace(type="text", text="raw")],
        model="claude-haiku-5-5",
        usage=SimpleNamespace(input_tokens=30, output_tokens=20),
    )


class FakeAnthropic:
    def __init__(self, response=None, error=None):
        self.messages = SimpleNamespace(parse=self._parse)
        self._response, self._error = response, error
        self.kwargs = None

    def _parse(self, **kwargs):
        self.kwargs = kwargs
        if self._error:
            raise self._error
        return self._response


def claude(client):
    return ClaudeClient(Settings(_env_file=None), client=client)


def status_error(cls, code, headers=None):
    response = httpx.Response(code, headers=headers or {}, request=REQUEST)
    return cls("boom", response=response, body=None)


def test_claude_success():
    client = FakeAnthropic(claude_response())
    result = claude(client).generate("sys", "user", Diagnosis)
    assert result.parsed == DIAGNOSIS
    assert (result.provider, result.input_tokens) == ("claude", 30)
    assert client.kwargs["output_format"] is Diagnosis
    assert client.kwargs["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_claude_rate_limit_is_retryable_with_retry_after():
    err = status_error(anthropic.RateLimitError, 429, {"retry-after": "3"})
    with pytest.raises(LLMError) as exc:
        claude(FakeAnthropic(error=err)).generate("s", "u", Diagnosis)
    assert (exc.value.retryable, exc.value.retry_after) == (True, 3.0)


@pytest.mark.parametrize(("code", "retryable"), [(529, True), (500, True), (400, False)])
def test_claude_status_errors_classified(code, retryable):
    with pytest.raises(LLMError) as exc:
        claude(FakeAnthropic(error=status_error(anthropic.APIStatusError, code))).generate(
            "s", "u", Diagnosis
        )
    assert exc.value.retryable is retryable


def test_claude_timeout_is_retryable():
    with pytest.raises(LLMError) as exc:
        claude(FakeAnthropic(error=anthropic.APITimeoutError(request=REQUEST))).generate(
            "s", "u", Diagnosis
        )
    assert exc.value.retryable is True


def test_claude_refusal_not_retryable_and_missing_output_is_invalid():
    with pytest.raises(LLMError, match="declined") as exc:
        claude(FakeAnthropic(claude_response(stop="refusal"))).generate("s", "u", Diagnosis)
    assert exc.value.retryable is False
    with pytest.raises(InvalidOutputError) as exc:
        claude(FakeAnthropic(claude_response(parsed=None))).generate("s", "u", Diagnosis)
    assert exc.value.raw_text == "raw"


def test_claude_sdk_retries_disabled_and_timeout_set():
    client = ClaudeClient(Settings(anthropic_api_key="k", llm_timeout_s=12, _env_file=None))
    assert client._client.max_retries == 0
    assert client._client.timeout == 12


@pytest.mark.parametrize("severity", ["urgent", "Critical", "sev1"])
def test_severity_outside_the_defined_levels_is_invalid_output(severity):
    bad = DIAGNOSIS.model_dump_json().replace('"severity":"high"', f'"severity":"{severity}"')

    with pytest.raises(InvalidOutputError):
        gemini(FakeGenai(gemini_response(parsed=None, text=bad))).generate("s", "u", Diagnosis)

    try:
        Diagnosis.model_validate_json(bad)
    except ValidationError as exc:
        error = exc
    with pytest.raises(InvalidOutputError):
        claude(FakeAnthropic(error=error)).generate("s", "u", Diagnosis)
