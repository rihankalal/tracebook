"""Application settings, read from environment variables (and an optional .env file)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field(
        default="postgresql+psycopg://tracebook:tracebook@localhost:5432/tracebook",
        description="SQLAlchemy URL for the Postgres database (psycopg 3 driver).",
    )
    log_level: str = "INFO"
    admin_token: SecretStr | None = Field(
        default=None,
        description="If set, POST /projects requires this value in the X-Admin-Token header.",
    )
    api_prefix: str = "/api/v1"

    # Retrieval (phase 3).
    embedding_backend: Literal["sentence-transformers", "hashing"] = Field(
        default="sentence-transformers",
        description="'hashing' is a dependency-free stand-in used by tests and quick demos.",
    )
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    retrieval_min_confidence: float = Field(
        default=0.45,
        ge=0.0,
        le=1.0,
        description="Below this confidence the best match is treated as no good match.",
    )

    # LLM (phase 3). Only services/llm.py talks to it.
    llm_backend: Literal["ollama", "disabled"] = "ollama"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"
    llm_timeout_seconds: float = Field(default=60.0, gt=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
