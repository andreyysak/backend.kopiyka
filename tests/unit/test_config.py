import pytest

from app.core.config import ConfigError, Settings, get_settings


def test_missing_required_variable_is_named(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.chdir(tmp_path)  # ignore the developer's .env
    monkeypatch.delenv("BOT_TOKEN")
    get_settings.cache_clear()
    with pytest.raises(ConfigError, match="BOT_TOKEN"):
        get_settings()
    get_settings.cache_clear()


def test_invalid_value_is_not_echoed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JWT_SECRET", "short-secret")
    get_settings.cache_clear()
    with pytest.raises(ConfigError) as error:
        get_settings()
    assert "short-secret" not in str(error.value)
    get_settings.cache_clear()


def test_empty_values_fall_back_to_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_UPLOAD_MB", "")
    assert Settings().max_upload_mb == 20  # type: ignore[call-arg]


def test_cors_origins_are_comma_separated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "http://a.test, http://b.test")
    assert Settings().cors_origins == ["http://a.test", "http://b.test"]  # type: ignore[call-arg]


def test_webhook_mode_requires_url_and_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOT_MODE", "webhook")
    monkeypatch.setenv("WEBHOOK_BASE_URL", "")
    get_settings.cache_clear()
    with pytest.raises(ConfigError, match="WEBHOOK_BASE_URL"):
        get_settings()
    get_settings.cache_clear()
