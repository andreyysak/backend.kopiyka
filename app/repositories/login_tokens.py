from datetime import timedelta

from sqlalchemy import delete, func, update

from app.db.models import LoginToken
from app.repositories.base import BaseRepository


class LoginTokenRepository(BaseRepository[LoginToken]):
    model = LoginToken

    async def create(self, user_id: int, token_hash: str, *, ttl: timedelta) -> None:
        # Old links of this user are useless once expired: clean them up on the way
        await self.session.execute(
            delete(LoginToken).where(
                LoginToken.user_id == user_id, LoginToken.expires_at <= func.now()
            )
        )
        # The database clock sets and checks expiry, so app and DB clocks need not agree
        token = LoginToken(user_id=user_id, token_hash=token_hash, expires_at=func.now() + ttl)
        self.session.add(token)
        await self.session.flush()

    async def consume(self, token_hash: str) -> int | None:
        """Mark a valid token used and return its owner. Atomic, so it works only once."""
        statement = (
            update(LoginToken)
            .where(
                LoginToken.token_hash == token_hash,
                LoginToken.used_at.is_(None),
                LoginToken.expires_at > func.now(),
            )
            .values(used_at=func.now())
            .returning(LoginToken.user_id)
        )
        return await self.session.scalar(statement)
