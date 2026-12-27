"""Settings, read from the environment or the .env file at the repo root."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """Secrets use SecretStr, so printing or logging the settings hides them."""

    # Errors hide input values, so a malformed key never reaches a log.
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True)

    postgres_user: str = "drugrag"
    postgres_password: SecretStr | None = None
    postgres_db: str = "drugrag"
    qdrant_url: str = "http://127.0.0.1:6333"
    phoenix_url: str = "http://127.0.0.1:6006"
    ollama_url: str = "http://127.0.0.1:11434"
    openfda_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
