import pytest

from app.config import Settings

FAKE_KEY = "not-a-real-key"


def test_secrets_are_hidden_when_settings_are_printed(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("POSTGRES_PASSWORD", "OPENFDA_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(name, FAKE_KEY)

    settings = Settings(_env_file=None)

    assert settings.openrouter_api_key is not None
    assert settings.openrouter_api_key.get_secret_value() == FAKE_KEY
    assert FAKE_KEY not in repr(settings)
    assert FAKE_KEY not in settings.model_dump_json()


def test_app_starts_without_any_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("POSTGRES_PASSWORD", "OPENFDA_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    settings = Settings(_env_file=None)

    assert settings.postgres_password is None
    assert settings.openrouter_api_key is None
