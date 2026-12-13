from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, field_validator


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    telegram_id: int
    username: str | None
    first_name: str | None
    last_name: str | None
    timezone: str = Field(examples=["Europe/Bratislava"])
    default_currency: str = Field(examples=["EUR"])


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timezone: str | None = Field(default=None, examples=["Europe/Bratislava"])
    default_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$", examples=["EUR"])

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str | None) -> str | None:
        if value is not None and value not in available_timezones():
            raise ValueError("unknown timezone")
        return value


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenPairRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
