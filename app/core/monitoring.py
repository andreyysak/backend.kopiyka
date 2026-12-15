"""Sentry for the whole process: the API, the bot and the receipt worker share it."""

import sentry_sdk

from app.core.config import Settings


def setup_sentry(settings: Settings) -> bool:
    """False when no DSN is set (development, tests): nothing is sent anywhere."""
    if settings.sentry_dsn is None:
        return False
    sentry_sdk.init(
        dsn=settings.sentry_dsn.get_secret_value(),
        environment=settings.env,
        traces_sample_rate=0.0,
    )
    return True
