"""Application settings loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]

class Settings(BaseSettings):
    """Runtime configuration. Secrets stay in env; never hard-code keys."""

    model_config = SettingsConfigDict(
        # Later files win: .env.development.local holds Vercel-pulled dev vars.
        env_file=(PROJECT_ROOT / ".env", PROJECT_ROOT / ".env.development.local"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    zomato_data_path: Path = Path("data/restaurants.parquet")

    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: str = ""
    llm_model: str = "openai/gpt-oss-120b"

    candidate_limit: int = 15
    result_limit: int = 5

    budget_low_max: int = 400
    budget_medium_max: int = 800

    api_host: str = "127.0.0.1"
    api_port: int = 8000
    api_base_url: str = "http://127.0.0.1:8000"

    @field_validator("zomato_data_path")
    @classmethod
    def _resolve_data_path(cls, value: Path) -> Path:
        """Resolve relative paths against the repo root so serverless CWD does not matter."""
        if value.is_absolute():
            return value
        from_root = PROJECT_ROOT / value
        return from_root if from_root.exists() else value

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_api_key.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
