"""Application settings, read from environment variables (and an optional .env file)."""

from functools import lru_cache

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


@lru_cache
def get_settings() -> Settings:
    return Settings()
