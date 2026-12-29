from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Look for .env in the repo root (shared with docker compose) and in backend/.
# Later files win, so backend/.env overrides the root one.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
_ENV_FILES = (_BACKEND_DIR.parent / ".env", _BACKEND_DIR / ".env")

Provider = Literal["gemini", "claude"]
_PROVIDER_NAMES = ("gemini", "claude")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILES, extra="ignore")

    # SQLite by default so the app runs without Docker; docker-compose sets a Postgres URL.
    database_url: str = "sqlite:///./incidents.db"

    # Primary LLM provider plus optional comma-separated fallbacks, e.g. FALLBACK_PROVIDERS=claude
    analysis_provider: Provider = "gemini"
    fallback_providers: str = ""
    analysis_max_tokens: int = 4096

    # "multi": specialist agents + root-cause synthesis; "single": one root-cause call.
    analysis_mode: Literal["single", "multi"] = "multi"
    agents_run_all: bool = False
    agent_max_concurrency: int = 3
    specialist_timeout_s: float = 90.0

    # Incidents analyzed at the same time; the rest wait in a queue.
    analysis_workers: int = 2
    # Submissions and retries allowed per client address per minute; 0 turns the limit off.
    rate_limit_per_minute: int = 20

    # The same errors from the same service within this window count as one incident; 0 = never.
    dedup_window_hours: int = 24

    llm_timeout_s: float = 30.0
    llm_max_attempts: int = 3
    llm_retry_base_delay_s: float = 0.5
    llm_retry_max_delay_s: float = 8.0
    circuit_failure_threshold: int = 5
    circuit_reset_s: float = 30.0

    # The SDK would read GOOGLE_API_KEY from the process environment only,
    # so we load it here (from .env) and pass it explicitly.
    google_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    # Gemini "thinking" tokens count toward the output limit, so leave headroom.
    gemini_max_output_tokens: int = 8192

    # anthropic_api_key falls back to ANTHROPIC_API_KEY in the environment.
    anthropic_api_key: str | None = None
    analysis_model: str = "claude-haiku-5-5"
    analysis_effort: str = "low"

    # Requests above max_request_chars are rejected; logs above analysis_max_chars are
    # trimmed (head, tail and error context kept) before they reach the LLM.
    max_request_chars: int = 1_000_000
    # What to do with lines that look like prompt injection: withhold them, or reject the request.
    injection_mode: Literal["isolate", "reject"] = "isolate"
    analysis_max_chars: int = 60_000

    @field_validator("fallback_providers")
    @classmethod
    def _known_providers(cls, value: str) -> str:
        unknown = [p for p in _split(value) if p not in _PROVIDER_NAMES]
        if unknown:
            raise ValueError(f"unknown provider(s): {', '.join(unknown)}")
        return value

    @property
    def provider_order(self) -> list[str]:
        return list(dict.fromkeys([self.analysis_provider, *_split(self.fallback_providers)]))


def _split(value: str) -> list[str]:
    return [p.strip().lower() for p in value.split(",") if p.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
