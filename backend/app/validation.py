"""The four layers model output must pass before the app uses it.

1. Syntax: is it JSON?                      (parse_output)
2. Schema: right fields, types and values?  (parse_output)
3. Semantic: does it obey the business rules? (validate_output)
4. Grounding: is it supported by the logs?    (validate_output)
"""

import re

from pydantic import BaseModel, ValidationError

from app.errors import InvalidOutputError
from app.preprocess import SIGNAL_RE, unverified_evidence
from app.schemas import Diagnosis, SpecialistFinding
from app.security import screen_output

MAX_GROUPS = 6
MAX_GROUP_LINES = 5
MAX_DESCRIPTION_CHARS = 2000
_MIN_QUOTE_CHARS = 8

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$")
_FATAL_RE = re.compile(r"\b(FATAL|PANIC)\b|panic:|OOMKilled|OutOfMemory")
# Specifics a model is likely to invent: IP addresses, exception names and 3+ digit numbers.
_CLAIM_RE = re.compile(
    r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\b[A-Za-z_][\w.]*(?:Error|Exception)\b|(?<![\w.])\d{3,}"
)


def schema_error(exc: ValidationError, *, provider: str, text: str | None) -> InvalidOutputError:
    """Label a pydantic failure as a syntax (layer 1) or schema (layer 2) problem."""
    errors = exc.errors(include_url=False, include_input=False)
    layer = "syntax" if errors[0]["type"] == "json_invalid" else "schema"
    detail = "; ".join(
        f"{'.'.join(map(str, e['loc'])) or 'output'}: {e['msg']}" for e in errors[:5]
    )
    return InvalidOutputError(
        f"{layer} validation failed: {detail}", provider=provider, raw_text=text
    )


def parse_output[T: BaseModel](schema: type[T], text: str | None, *, provider: str) -> T:
    """Layers 1 and 2. Markdown code fences around the JSON are tolerated."""
    if not text:
        raise InvalidOutputError(
            "syntax validation failed: empty reply", provider=provider, raw_text=text
        )
    try:
        return schema.model_validate_json(_FENCE_RE.sub("", text))
    except ValidationError as exc:
        raise schema_error(exc, provider=provider, text=text) from exc


def validate_output(output: BaseModel, *, logs: str, service: str | None) -> None:
    """Layers 3 and 4. `logs` must be exactly what the model was shown."""
    for layer, check in (("semantic", _semantic_problems), ("grounding", _grounding_problems)):
        problems = check(output, logs, service)
        if problems:
            # The messages can quote model output, which is untrusted.
            detail, _ = screen_output("; ".join(problems[:5]))
            raise InvalidOutputError(f"{layer} validation failed: {detail}", provider="validation")


def _semantic_problems(output: BaseModel, logs: str, service: str | None) -> list[str]:
    problems = []
    if isinstance(output, SpecialistFinding):
        if not output.summary.strip():
            problems.append("summary is empty")
        if not output.relevant and (output.evidence or output.recommended_steps):
            problems.append("a finding marked not relevant must have no evidence or steps")
        return problems
    if not isinstance(output, Diagnosis):
        return problems

    if not output.root_cause.strip() or not output.log_description.strip():
        problems.append("root_cause and log_description must not be blank")
    if len(output.log_description) > MAX_DESCRIPTION_CHARS:
        problems.append(f"log_description is over {MAX_DESCRIPTION_CHARS} characters")
    if not output.recommended_actions:
        problems.append("at least one recommended action is required")
    if any(not a.description.strip() for a in output.recommended_actions):
        problems.append("every recommended action needs a description")
    if len(output.log_groups) > MAX_GROUPS:
        problems.append(f"more than {MAX_GROUPS} log groups")
    if any(not 1 <= len(g.lines) <= MAX_GROUP_LINES for g in output.log_groups):
        problems.append(f"each log group needs 1 to {MAX_GROUP_LINES} lines")
    if output.confidence != "low" and not output.evidence:
        problems.append("medium or high confidence requires evidence")
    if output.severity in ("critical", "high") and not SIGNAL_RE.search(logs):
        problems.append(f"severity {output.severity} but the logs show no warning or failure")
    if output.severity == "low" and _FATAL_RE.search(logs):
        problems.append("severity low but the logs show a fatal error or out-of-memory kill")
    return problems


def _grounding_problems(output: BaseModel, logs: str, service: str | None) -> list[str]:
    if isinstance(output, Diagnosis):
        quotes = output.evidence + [line for g in output.log_groups for line in g.lines]
        claims = f"{output.root_cause}\n{output.log_description}"
    elif isinstance(output, SpecialistFinding):
        quotes = output.evidence
        claims = f"{output.summary}\n{output.suspected_cause or ''}"
    else:
        return []

    whole_lines = {line.strip() for line in logs.split("\n")}
    problems = [f"quote not found in the logs: {q!r}" for q in unverified_evidence(quotes, logs)]
    problems += [
        f"quote too short to support anything: {q!r}"
        for q in quotes
        if len(q.strip()) < _MIN_QUOTE_CHARS and q.strip() not in whole_lines
    ]

    source = f"{logs}\n{service or ''}".lower()
    digits_source = source.replace(",", "")
    for claim in dict.fromkeys(_CLAIM_RE.findall(claims.replace(",", ""))):
        if claim.lower() not in digits_source:
            problems.append(f"'{claim}' does not appear in the logs")

    if isinstance(output, Diagnosis) and not service:
        name = output.affected_service.strip().lower()
        if name != "unknown" and name not in source:
            problems.append(f"affected_service '{name}' is not named in the logs; use 'unknown'")
    return problems
