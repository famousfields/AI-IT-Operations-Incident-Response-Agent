import anthropic
from pydantic import ValidationError

from app.config import Settings
from app.errors import InvalidOutputError, LLMError
from app.llm.base import LLMResponse, T


class ClaudeClient:
    provider = "claude"

    def __init__(self, settings: Settings, client: anthropic.Anthropic | None = None):
        if client is None:
            try:
                client = anthropic.Anthropic(
                    api_key=settings.anthropic_api_key,
                    timeout=settings.llm_timeout_s,
                    max_retries=0,
                )
            except anthropic.AnthropicError as exc:
                raise self._error("ANTHROPIC_API_KEY is not set (add it to .env).") from exc
        self._settings = settings
        self._client = client

    def _error(
        self, message: str, *, retryable: bool = False, retry_after: float | None = None
    ) -> LLMError:
        return LLMError(
            message, provider=self.provider, retryable=retryable, retry_after=retry_after
        )

    def generate(self, system: str, user: str, schema: type[T]) -> LLMResponse[T]:
        s = self._settings
        try:
            response = self._client.messages.parse(
                model=s.analysis_model,
                max_tokens=s.analysis_max_tokens,
                output_config={"effort": s.analysis_effort},
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
                output_format=schema,
            )
        except ValidationError as exc:  # the SDK validates the reply against the schema
            raise InvalidOutputError(
                f"returned output that does not match the schema: {exc}", provider=self.provider
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise self._error(f"could not reach the API: {exc}", retryable=True) from exc
        except anthropic.RateLimitError as exc:
            raise self._error(
                "rate limit reached", retryable=True, retry_after=_retry_after(exc)
            ) from exc
        except anthropic.APIStatusError as exc:
            raise self._error(
                f"API error {exc.status_code}: {exc.message}",
                retryable=exc.status_code >= 500,
                retry_after=_retry_after(exc),
            ) from exc

        if response.stop_reason == "refusal":
            raise self._error("declined to analyze these logs")
        if response.stop_reason == "max_tokens":
            raise self._error("output was cut off (max_tokens reached)")
        if response.parsed_output is None:
            raw = "".join(getattr(block, "text", "") for block in response.content)
            raise InvalidOutputError(
                "returned no valid structured output", provider=self.provider, raw_text=raw
            )

        return LLMResponse(
            parsed=response.parsed_output,
            model=response.model,
            provider=self.provider,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )


def _retry_after(exc: anthropic.APIStatusError) -> float | None:
    try:
        return float(exc.response.headers.get("retry-after", ""))
    except (AttributeError, ValueError):
        return None
