from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.repositories.users import UserRepository
from app.services.currency import CurrencyService


class TelegramProfile(Protocol):
    """What Telegram tells us about a person: an aiogram `User` or login widget data."""

    @property
    def id(self) -> int: ...
    @property
    def username(self) -> str | None: ...
    @property
    def first_name(self) -> str | None: ...
    @property
    def last_name(self) -> str | None: ...
    @property
    def language_code(self) -> str | None: ...


class UserService:
    def __init__(self, session: AsyncSession) -> None:
        self.users = UserRepository(session)

    async def get_or_create_from_telegram(self, profile: TelegramProfile) -> User:
        """Find the user by `telegram_id`; write only when something is new or changed."""
        user = await self.users.get_by_telegram_id(profile.id)
        if user is not None and self._is_current(user, profile):
            return user
        return await self.users.upsert_from_telegram(
            profile.id,
            username=profile.username,
            first_name=profile.first_name,
            last_name=profile.last_name,
            language_code=profile.language_code,
        )

    async def update_preferences(
        self, user: User, *, timezone: str | None = None, default_currency: str | None = None
    ) -> User:
        # Sums follow the base currency and the day, which depends on the timezone
        reconvert = (timezone is not None and timezone != user.timezone) or (
            default_currency is not None and default_currency != user.default_currency
        )
        if timezone is not None:
            user.timezone = timezone
        if default_currency is not None:
            user.default_currency = default_currency
        await self.users.session.flush()
        if reconvert:
            await CurrencyService(self.users.session).recompute_user(user)
        return user

    @staticmethod
    def _is_current(user: User, profile: TelegramProfile) -> bool:
        return (
            user.username == profile.username
            and user.first_name == profile.first_name
            and user.last_name == profile.last_name
            and (profile.language_code is None or user.language_code == profile.language_code)
        )
