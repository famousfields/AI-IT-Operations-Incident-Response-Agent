from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from app.config import Settings
from app.errors import InvalidOutputError, LLMError
from app.llm.base import LLMResponse, T, parse_json_output

_BLOCKED_FINISH = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"}


class GeminiClient:
    provider = "gemini"

    def __init__(self, settings: Settings, client: genai.Client | None = None):
        if client is None:
            if not settings.google_api_key:
                raise self._error("GOOGLE_API_KEY is not set (add it to .env).")
            client = genai.Client(
                api_key=settings.google_api_key,
                http_options=genai_types.HttpOptions(timeout=int(settings.llm_timeout_s * 1000)),
            )
        self._settings = settings
        self._client = client

    def _error(self, message: str, *, retryable: bool = False) -> LLMError:
        return LLMError(message, provider=self.provider, retryable=retryable)

    def generate(self, system: str, user: str, schema: type[T]) -> LLMResponse[T]:
        s = self._settings
        try:
            response = self._client.models.generate_content(
                model=s.gemini_model,
                contents=user,
                config=genai_types.GenerateContentConfig(
                    system_instruction=system,
                    response_mime_type="application/json",
                    response_schema=schema,
                    max_output_tokens=s.gemini_max_output_tokens,
                ),
            )
        except genai_errors.APIError as exc:
            code = exc.code or 0
            if code == 429:
                raise self._error("rate limit / free-tier quota reached", retryable=True) from exc
            raise self._error(f"API error {code}: {exc.message}", retryable=code >= 500) from exc
        except Exception as exc:  # network failures and timeouts surface as httpx errors
            raise self._error(f"could not reach the API: {exc}", retryable=True) from exc

        if response.prompt_feedback and response.prompt_feedback.block_reason:
            raise self._error(f"blocked the request ({response.prompt_feedback.block_reason})")
        candidate = response.candidates[0] if response.candidates else None
        finish = candidate.finish_reason.name if candidate and candidate.finish_reason else None
        if finish == "MAX_TOKENS":
            raise self._error("output was cut off (max output tokens reached)")
        if finish in _BLOCKED_FINISH:
            raise self._error(f"declined to analyze these logs ({finish})")

        parsed = response.parsed
        if not isinstance(parsed, schema):
            text = _response_text(response)
            parsed = parse_json_output(schema, text)
            if parsed is None:
                raise InvalidOutputError(
                    "returned no valid structured output", provider=self.provider, raw_text=text
                )

        usage = response.usage_metadata
        return LLMResponse(
            parsed=parsed,
            model=response.model_version or s.gemini_model,
            provider=self.provider,
            input_tokens=(usage.prompt_token_count or 0) if usage else 0,
            output_tokens=(usage.candidates_token_count or 0) if usage else 0,
        )


def _response_text(response) -> str | None:
    try:
        return getattr(response, "text", None)
    except Exception:  # noqa: BLE001 - the SDK property raises on some malformed candidates
        return None
