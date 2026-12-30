"""Settings, read from the environment or the .env file at the repo root."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """Secrets use SecretStr, so printing or logging the settings hides them."""

    # Errors hide input values, so a malformed key never reaches a log.
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True)

    postgres_user: str = "drugrag"
    postgres_password: SecretStr | None = None
    postgres_db: str = "drugrag"
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    # Traces go to LangSmith if there is a key. Accounts in Europe need another endpoint.
    langsmith_api_key: SecretStr | None = None
    langsmith_endpoint: str = "https://api.smith.langchain.com"
    ollama_url: str = "http://127.0.0.1:11434"
    answer_model: str = "gemma4:12b"
    openfda_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    # A paid model also needs this switch, so a changed model name alone costs nothing.
    paid_models: bool = False
    # 64 characters, 0 to 9 and a to f. Encrypts saved conversations.
    conversation_key: SecretStr | None = None

    def database_url(self) -> URL:
        """The password stays hidden when this URL is printed."""
        password = self.postgres_password.get_secret_value() if self.postgres_password else None
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
