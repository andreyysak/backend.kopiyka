import pytest
from pydantic import SecretStr

from app.core import monitoring
from app.core.config import Settings


def test_sentry_stays_off_without_a_dsn(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(monitoring.sentry_sdk, "init", lambda **kwargs: calls.append(kwargs))

    assert monitoring.setup_sentry(settings) is False
    assert calls == []


def test_sentry_starts_with_a_dsn_and_the_environment(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(monitoring.sentry_sdk, "init", lambda **kwargs: calls.append(kwargs))
    configured = settings.model_copy(
        update={"sentry_dsn": SecretStr("https://key@o1.ingest.sentry.io/1")}
    )

    assert monitoring.setup_sentry(configured) is True
    assert calls[0]["dsn"] == "https://key@o1.ingest.sentry.io/1"
    assert calls[0]["environment"] == "dev"
