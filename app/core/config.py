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
    ocr_languages: str = "ukr+eng"
    tesseract_cmd: str = "tesseract"

    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:4200"]
    frontend_url: str = "http://localhost:4200"

    @field_validator("database_url")
    @classmethod
    def _require_asyncpg(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("must start with postgresql+asyncpg://")
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        """Accept a comma-separated string: `http://a,http://b`."""
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @model_validator(mode="after")
    def _require_webhook_settings(self) -> Self:
        if self.bot_mode == "webhook" and not (
            self.webhook_base_url and self.webhook_secret
        ):
            raise ValueError(
                "BOT_MODE=webhook requires WEBHOOK_BASE_URL and WEBHOOK_SECRET"
            )
        return self


class ConfigError(RuntimeError):
    """Invalid or incomplete configuration."""


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()  # type: ignore[call-arg]
    except ValidationError as exc:
        problems = [
            f"  {'.'.join(str(part) for part in error['loc']).upper() or 'CONFIG'}: {error['msg']}"
            for error in exc.errors()
        ]
        raise ConfigError(
            "Invalid configuration, check .env (see .env.example):\n"
            + "\n".join(problems)
        ) from None
