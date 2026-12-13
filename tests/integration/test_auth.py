from datetime import UTC, datetime, timedelta

import jwt
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import telegram_auth
from app.core.config import Settings
from app.core.security import create_access_token, create_refresh_token
from app.db.models import User


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def forged(settings: Settings, secret: str | None = None, **claims: object) -> str:
    payload = {"sub": "1", "type": "access", "exp": datetime.now(UTC) + timedelta(minutes=1)}
    payload |= claims
    payload = {key: value for key, value in payload.items() if value is not None}
    return jwt.encode(payload, secret or settings.jwt_secret.get_secret_value(), "HS256")


async def test_me(client: AsyncClient, user: User, auth_headers: dict[str, str]) -> None:
    response = await client.get("/api/v1/auth/me", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["telegram_id"] == user.telegram_id


async def test_missing_token(client: AsyncClient) -> None:
    response = await client.get("/api/v1/auth/me")
    assert (response.status_code, response.json()["error"]["code"]) == (401, "unauthorized")


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": datetime.now(UTC) - timedelta(seconds=1)},  # expired
        {"secret": "another-secret-another-secret-another"},  # forged signature
        {"type": "refresh"},  # wrong token type
        {"sub": "999999"},  # unknown user
        {"sub": "not-a-number"},
        {"exp": None},  # never expiring
    ],
)
async def test_invalid_tokens(
    client: AsyncClient, user: User, settings: Settings, claims: dict[str, object]
) -> None:
    claims = {"sub": str(user.id), **claims}
    token = forged(settings, **claims)  # type: ignore[arg-type]
    response = await client.get("/api/v1/auth/me", headers=bearer(token))
    assert (response.status_code, response.json()["error"]["code"]) == (401, "invalid_token")


async def test_garbage_token(client: AsyncClient) -> None:
    response = await client.get("/api/v1/auth/me", headers=bearer("garbage"))
    assert response.json()["error"]["code"] == "invalid_token"


async def test_disabled_user_is_rejected(
    client: AsyncClient, session: AsyncSession, user: User, auth_headers: dict[str, str]
) -> None:
    user.is_active = False
    await session.flush()
    assert (await client.get("/api/v1/auth/me", headers=auth_headers)).status_code == 401


async def test_refresh(client: AsyncClient, user: User, settings: Settings) -> None:
    body = {"refresh_token": create_refresh_token(user.id, settings)}
    response = await client.post("/api/v1/auth/refresh", json=body)
    assert response.status_code == 200
    new_access = response.json()["access_token"]
    assert (await client.get("/api/v1/auth/me", headers=bearer(new_access))).status_code == 200


async def test_access_token_cannot_refresh(
    client: AsyncClient, user: User, settings: Settings
) -> None:
    body = {"refresh_token": create_access_token(user.id, settings)}
    response = await client.post("/api/v1/auth/refresh", json=body)
    assert response.status_code == 401


async def test_update_preferences(client: AsyncClient, auth_headers: dict[str, str]) -> None:
    body = {"timezone": "Europe/Bratislava", "default_currency": "EUR"}
    response = await client.patch("/api/v1/auth/me", json=body, headers=auth_headers)
    assert response.status_code == 200
    assert body.items() <= response.json().items()


@pytest.mark.parametrize(
    "body", [{"timezone": "Mars/Olympus"}, {"default_currency": "euro"}, {"telegram_id": 5}]
)
async def test_invalid_preferences(
    client: AsyncClient, auth_headers: dict[str, str], body: dict[str, object]
) -> None:
    response = await client.patch("/api/v1/auth/me", json=body, headers=auth_headers)
    assert (response.status_code, response.json()["error"]["code"]) == (422, "validation_error")


def widget_data(settings: Settings, **fields: object) -> dict[str, object]:
    data = {"id": 555, "first_name": "Оля", "auth_date": int(datetime.now(UTC).timestamp())}
    data |= fields
    signed = {key: str(value) for key, value in data.items()}
    return data | {"hash": telegram_auth.sign(signed, settings.bot_token.get_secret_value())}


async def test_telegram_login_creates_the_user_once(
    client: AsyncClient, settings: Settings
) -> None:
    first = await client.post("/api/v1/auth/telegram", json=widget_data(settings))
    again = await client.post(
        "/api/v1/auth/telegram", json=widget_data(settings, username="olia", extra_field="x")
    )

    assert first.status_code == again.status_code == 200
    assert first.json()["user"]["id"] == again.json()["user"]["id"]
    assert again.json()["user"]["username"] == "olia"
    headers = bearer(again.json()["access_token"])
    assert (await client.get("/api/v1/auth/me", headers=headers)).status_code == 200


async def test_telegram_login_rejects_a_bad_hash(client: AsyncClient, settings: Settings) -> None:
    body = widget_data(settings) | {"id": 556}
    response = await client.post("/api/v1/auth/telegram", json=body)
    assert (response.status_code, response.json()["error"]["code"]) == (
        401,
        "invalid_telegram_auth",
    )
