from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import UnauthorizedError
from app.core.security import TokenType, create_access_token, create_refresh_token, decode_token
from app.db.models import User
from app.repositories.users import UserRepository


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

    async def get_active_user(self, user_id: int) -> User:
        """The owner of a token; deleted or disabled accounts are rejected."""
        user = await self.users.get(user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError(code="invalid_token")
        return user

    async def refresh(self, refresh_token: str) -> TokenPair:
        user_id = decode_token(refresh_token, TokenType.REFRESH, self.settings)
        return self.issue_tokens(await self.get_active_user(user_id))
