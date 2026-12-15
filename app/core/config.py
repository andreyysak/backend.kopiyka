"""Application settings, read from the environment and `.env`."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,  # never echo secrets in startup errors
    )

    env: Literal["dev", "prod"] = "dev"
    database_url: str

    bot_token: SecretStr
    bot_mode: Literal["polling", "webhook"] = "polling"
    webhook_base_url: str | None = None
    webhook_secret: SecretStr | None = None

    jwt_secret: SecretStr = Field(min_length=32)
    jwt_access_ttl_min: int = Field(default=15, gt=0)
    jwt_refresh_ttl_days: int = Field(default=30, gt=0)

    storage_dir: Path = Path("./storage")
    max_upload_mb: int = Field(default=20, gt=0)

    receipt_worker_concurrency: int = Field(default=2, gt=0)
    ocr_languages: str = "ukr+eng+slk+ces+pol"
    tesseract_cmd: str = "tesseract"

    # Personal monobank API: for the owner only (bank terms), so it lives here, not in the DB
    monobank_token: SecretStr | None = None
    monobank_telegram_id: int | None = None  # whose expenses these are
    monobank_sync_minutes: int = Field(default=10, gt=0)

    # National Bank of Ukraine rates, for amounts in a currency other than the user's own
    rates_sync_hours: int = Field(default=6, gt=0)

    # Protect OCR and the bot from floods; an album is up to 10 messages at once
    receipts_daily_limit: int = Field(default=50, gt=0)
    throttle_rate: float = Field(default=1.0, gt=0)  # messages per second in the long run
    throttle_burst: int = Field(default=20, gt=0)
    # Closed testing: only these people. Empty means everyone
    allowed_telegram_ids: Annotated[list[int], NoDecode] = []

    budget_check_seconds: float = Field(default=30, gt=0)

    # Operations. Sentry is off without a DSN; the admin gets a Telegram message when
    # recognition keeps failing (a broken Tesseract or a full disk, not one bad photo)
    sentry_dsn: SecretStr | None = None
    admin_telegram_id: int | None = None
    failure_alert_streak: int = Field(default=5, gt=0)
    failure_check_seconds: float = Field(default=60, gt=0)

    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:4200"]
    frontend_url: str = "http://localhost:4200"

    @field_validator("database_url")
    @classmethod
    def _require_asyncpg(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("must start with postgresql+asyncpg://")
        return value

    @field_validator("cors_origins", "allowed_telegram_ids", mode="before")
    @classmethod
    def _split_list(cls, value: object) -> object:
        """Accept a comma-separated string: `http://a,http://b`."""
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    def is_allowed(self, telegram_id: int) -> bool:
        return not self.allowed_telegram_ids or telegram_id in self.allowed_telegram_ids

    @model_validator(mode="after")
    def _require_webhook_settings(self) -> Self:
        if self.bot_mode == "webhook" and not (self.webhook_base_url and self.webhook_secret):
            raise ValueError("BOT_MODE=webhook requires WEBHOOK_BASE_URL and WEBHOOK_SECRET")
        return self

    @model_validator(mode="after")
    def _require_both_monobank_settings(self) -> Self:
        if (self.monobank_token is None) != (self.monobank_telegram_id is None):
            raise ValueError("set both MONOBANK_TOKEN and MONOBANK_TELEGRAM_ID, or neither")
        return self


class ConfigError(RuntimeError):
    """Invalid or incomplete configuration."""


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        problems = [
            f"  {'.'.join(str(part) for part in error['loc']).upper() or 'CONFIG'}: {error['msg']}"
            for error in exc.errors()
        ]
        raise ConfigError(
            "Invalid configuration, check .env (see .env.example):\n" + "\n".join(problems)
        ) from None
