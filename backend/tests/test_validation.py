import pytest

from app.errors import InvalidOutputError
from app.llm.base import LLMResponse
from app.llm.resilience import CircuitBreaker, ResilientLLMClient, RetryPolicy
from app.schemas import Diagnosis
from app.validation import parse_output, validate_output
from tests.fakes import DIAGNOSIS

LOGS = "ERROR checkout-api connection pool exhausted"


def check(logs=LOGS, service=None, **changes):
    validate_output(DIAGNOSIS.model_copy(update=changes), logs=logs, service=service)


def test_good_output_passes_every_layer():
    check()
    assert parse_output(Diagnosis, DIAGNOSIS.model_dump_json(), provider="p") == DIAGNOSIS


@pytest.mark.parametrize(
    ("text", "layer"),
    [("", "syntax"), ("{not json", "syntax"), ('{"severity": "urgent"}', "schema")],
)
def test_syntax_and_schema_layers(text, layer):
    with pytest.raises(InvalidOutputError, match=f"{layer} validation failed"):
        parse_output(Diagnosis, text, provider="p")


@pytest.mark.parametrize(
    "changes",
    [
        {"recommended_actions": []},
        {"evidence": []},
        {"root_cause": "  "},
        {"log_groups": DIAGNOSIS.log_groups * 7},
    ],
)
def test_semantic_layer(changes):
    with pytest.raises(InvalidOutputError, match="semantic validation failed"):
        check(**changes)


@pytest.mark.parametrize(
    ("logs", "severity"),
    [("INFO connection pool exhausted", "high"), ("FATAL connection pool exhausted", "low")],
)
def test_severity_must_fit_the_logs(logs, severity):
    with pytest.raises(InvalidOutputError, match="semantic"):
        check(logs=logs, severity=severity)


@pytest.mark.parametrize(
    "changes",
    [
        {"evidence": ["disk is full on node 3"]},
        {"evidence": ["pool"]},
        {"root_cause": "The server at 10.9.8.7 refused connections."},
        {"root_cause": "A NullPointerException in the pool."},
        {"log_description": "Requests failed with status 503."},
        {"affected_service": "billing-api"},
    ],
)
def test_grounding_layer(changes):
    with pytest.raises(InvalidOutputError, match="grounding validation failed"):
        check(**changes)


class Replies:
    provider = "p"

    def __init__(self, *outputs):
        self.outputs, self.prompts = list(outputs), []

    def generate(self, system, user, schema):
        self.prompts.append(user)
        return LLMResponse(parsed=self.outputs.pop(0), model="m", provider="p")


BAD = DIAGNOSIS.model_copy(update={"evidence": ["invented line about disks"]})


def resilient(inner):
    return ResilientLLMClient(inner, RetryPolicy(), CircuitBreaker())


def validate(output):
    validate_output(output, logs=LOGS, service=None)


def test_rejected_output_gets_one_correction_with_the_reason():
    inner = Replies(BAD, DIAGNOSIS)
    result = resilient(inner).generate("s", "u", Diagnosis, validate)
    assert result.parsed == DIAGNOSIS
    assert "grounding validation failed" in inner.prompts[1]


def test_output_that_stays_invalid_is_rejected():
    inner = Replies(BAD, BAD)
    with pytest.raises(InvalidOutputError):
        resilient(inner).generate("s", "u", Diagnosis, validate)
    assert len(inner.prompts) == 2
