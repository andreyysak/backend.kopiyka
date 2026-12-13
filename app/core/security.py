"""JWT access/refresh tokens (HS256). Stateless: nothing is stored server-side."""

from datetime import UTC, datetime, timedelta
from enum import StrEnum

import jwt

from app.core.config import Settings
from app.core.exceptions import UnauthorizedError

ALGORITHM = "HS256"


class TokenType(StrEnum):
    ACCESS = "access"
    REFRESH = "refresh"


def _create(user_id: int, token_type: TokenType, ttl: timedelta, settings: Settings) -> str:
    now = datetime.now(UTC)
    claims = {"sub": str(user_id), "type": token_type, "iat": now, "exp": now + ttl}
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm=ALGORITHM)


def create_access_token(user_id: int, settings: Settings) -> str:
    ttl = timedelta(minutes=settings.jwt_access_ttl_min)
    return _create(user_id, TokenType.ACCESS, ttl, settings)


def create_refresh_token(user_id: int, settings: Settings) -> str:
    ttl = timedelta(days=settings.jwt_refresh_ttl_days)
    return _create(user_id, TokenType.REFRESH, ttl, settings)


def decode_token(token: str, expected: TokenType, settings: Settings) -> int:
    """Return the user id, or raise `UnauthorizedError` (`invalid_token`)."""
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[ALGORITHM],
            options={"require": ["sub", "type", "exp"]},
        )
        # A refresh token must not work as an access token, and vice versa
        if claims["type"] != expected:
            raise UnauthorizedError(code="invalid_token")
        return int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError) as exc:
        raise UnauthorizedError(code="invalid_token") from exc
