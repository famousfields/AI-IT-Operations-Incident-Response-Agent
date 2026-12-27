import re
from dataclasses import dataclass
from typing import Protocol, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class LLMResponse[T: BaseModel]:
    parsed: T
    model: str
    provider: str
    input_tokens: int = 0
    output_tokens: int = 0


class LLMClient(Protocol):
    provider: str

    def generate(self, system: str, user: str, schema: type[T]) -> LLMResponse[T]: ...


_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$")


def parse_json_output[T: BaseModel](schema: type[T], text: str | None) -> T | None:
    """Best-effort local repair: accept JSON wrapped in markdown code fences."""
    if not text:
        return None
    try:
        return schema.model_validate_json(_FENCE_RE.sub("", text))
    except ValidationError:
        return None
