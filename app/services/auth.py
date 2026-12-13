from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import telegram_auth
from app.core.config import Settings
from app.core.exceptions import UnauthorizedError
from app.core.security import TokenType, create_access_token, create_refresh_token, decode_token
from app.db.models import User
from app.repositories.users import UserRepository
from app.services.users import TelegramProfile, UserService


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str
    refresh_token: str


class AuthService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.users = UserRepository(session)
        self.settings = settings

    def issue_tokens(self, user: User) -> TokenPair:
        return TokenPair(
            create_access_token(user.id, self.settings),
            create_refresh_token(user.id, self.settings),
        )

    async def login_with_telegram(
        self, profile: TelegramProfile, signed_fields: Mapping[str, str], received_hash: str
    ) -> tuple[TokenPair, User]:
        """Login widget: trust the profile only if Telegram signed it recently."""
        bot_token = self.settings.bot_token.get_secret_value()
        if not telegram_auth.is_valid(signed_fields, received_hash, bot_token):
            raise UnauthorizedError(code="invalid_telegram_auth")
        user = await UserService(self.users.session).get_or_create_from_telegram(profile)
        if not user.is_active:
            raise UnauthorizedError
        return self.issue_tokens(user), user

    async def get_active_user(self, user_id: int) -> User:
        """The owner of a token; deleted or disabled accounts are rejected."""
        user = await self.users.get(user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError(code="invalid_token")
        return user

    async def refresh(self, refresh_token: str) -> TokenPair:
        user_id = decode_token(refresh_token, TokenType.REFRESH, self.settings)
        return self.issue_tokens(await self.get_active_user(user_id))
