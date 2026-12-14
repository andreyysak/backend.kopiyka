import hashlib
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import telegram_auth
from app.core.config import Settings
from app.core.exceptions import PermissionDeniedError, UnauthorizedError
from app.core.security import TokenType, create_access_token, create_refresh_token, decode_token
from app.db.models import User
from app.repositories.login_tokens import LoginTokenRepository
from app.repositories.users import UserRepository
from app.services.users import TelegramProfile, UserService

LOGIN_LINK_TTL = timedelta(minutes=5)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str
    refresh_token: str


class AuthService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.users = UserRepository(session)
        self.login_tokens = LoginTokenRepository(session)
        self.settings = settings

    def issue_tokens(self, user: User) -> TokenPair:
        return TokenPair(
            create_access_token(user.id, self.settings),
            create_refresh_token(user.id, self.settings),
        )

    async def create_login_link(self, user: User) -> str:
        """A one-time link to the web client, valid for five minutes."""
        token = secrets.token_urlsafe(32)
        await self.login_tokens.create(user.id, _hash(token), ttl=LOGIN_LINK_TTL)
        base = self.settings.frontend_url.rstrip("/")
        return f"{base}/auth/callback?{urlencode({'token': token})}"

    async def login_with_link_token(self, token: str) -> tuple[TokenPair, User]:
        user_id = await self.login_tokens.consume(_hash(token))
        if user_id is None:
            raise UnauthorizedError(code="invalid_login_token")
        user = await self.get_active_user(user_id)
        return self.issue_tokens(user), user

    async def login_with_telegram(
        self, profile: TelegramProfile, signed_fields: Mapping[str, str], received_hash: str
    ) -> tuple[TokenPair, User]:
        """Login widget: trust the profile only if Telegram signed it recently."""
        bot_token = self.settings.bot_token.get_secret_value()
        if not telegram_auth.is_valid(signed_fields, received_hash, bot_token):
            raise UnauthorizedError(code="invalid_telegram_auth")
        if not self.settings.is_allowed(profile.id):  # before an account is created
            raise PermissionDeniedError(code="closed_testing")
        user = await UserService(self.users.session).get_or_create_from_telegram(profile)
        if not user.is_active:
            raise UnauthorizedError
        return self.issue_tokens(user), user

    async def get_active_user(self, user_id: int) -> User:
        """The owner of a token; deleted or disabled accounts are rejected."""
        user = await self.users.get(user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError(code="invalid_token")
        if not self.settings.is_allowed(user.telegram_id):  # removed from the testers
            raise PermissionDeniedError(code="closed_testing")
        return user

    async def refresh(self, refresh_token: str) -> TokenPair:
        user_id = decode_token(refresh_token, TokenType.REFRESH, self.settings)
        return self.issue_tokens(await self.get_active_user(user_id))
