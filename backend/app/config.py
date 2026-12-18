from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# Look for .env in the repo root (shared with docker compose) and in backend/.
# Later files win, so backend/.env overrides the root one.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
_ENV_FILES = (_BACKEND_DIR.parent / ".env", _BACKEND_DIR / ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILES, extra="ignore")

    # SQLite by default so the app runs without Docker; docker-compose sets a Postgres URL.
    database_url: str = "sqlite:///./incidents.db"

    # Which LLM does the analysis: "gemini" (free tier available) or "claude".
    analysis_provider: Literal["gemini", "claude"] = "gemini"
    analysis_max_tokens: int = 4096

    # Gemini. The SDK would read GOOGLE_API_KEY from the process environment only,
    # so we load it here (from .env) and pass it explicitly.
    google_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    # Gemini 2.5 "thinking" tokens count toward the output limit, so leave headroom.
    gemini_max_output_tokens: int = 8192

    # Claude (pay as you go). anthropic_api_key falls back to ANTHROPIC_API_KEY in the environment.
    anthropic_api_key: str | None = None
    analysis_model: str = "claude-haiku-5-5"
    analysis_effort: str = "low"

    max_log_chars: int = 200_000


@lru_cache
def get_settings() -> Settings:
    return Settings()
