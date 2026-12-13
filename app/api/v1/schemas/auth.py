from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, field_validator


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(examples=[1])
    telegram_id: int = Field(examples=[123456789])
    username: str | None = Field(examples=["olia"])
    first_name: str | None = Field(examples=["Оля"])
    last_name: str | None = Field(examples=["Коваль"])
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


class TelegramLogin(BaseModel):
    """Data from the Telegram Login Widget, passed through as received."""

    # Unknown fields are part of the signature, so they must be kept
    model_config = ConfigDict(extra="allow")

    id: int
    first_name: str | None = None
    last_name: str | None = None
    username: str | None = None
    photo_url: str | None = None
    auth_date: int
    hash: str

    @property
    def language_code(self) -> None:
        return None  # the widget does not send it

    def signed_fields(self) -> dict[str, str]:
        data = self.model_dump(exclude={"hash"}, exclude_none=True)
        return {key: str(value) for key, value in data.items()}


class TokenLogin(BaseModel):
    token: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenPairRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class LoginResult(TokenPairRead):
    user: UserRead
