from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, TypeVar

from pydantic import BaseModel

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

    def generate(
        self,
        system: str,
        user: str,
        schema: type[T],
        validate: Callable[[T], None] | None = None,
    ) -> LLMResponse[T]:
        """`validate` raises InvalidOutputError to reject a reply that parsed."""
        ...
