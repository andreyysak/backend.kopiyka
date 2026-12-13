from fastapi import APIRouter

from app.api.deps import CurrentUser, SessionDep, SettingsDep
from app.api.v1.schemas.auth import (
    LoginResult,
    RefreshRequest,
    TelegramLogin,
    TokenLogin,
    TokenPairRead,
    UserRead,
    UserUpdate,
)
from app.db.models import User
from app.services.auth import AuthService, TokenPair
from app.services.users import UserService

router = APIRouter(prefix="/auth", tags=["auth"])


def _login_result(tokens: TokenPair, user: User) -> LoginResult:
    return LoginResult(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        user=UserRead.model_validate(user),
    )


@router.post("/telegram", name="telegram_login")
async def telegram(body: TelegramLogin, session: SessionDep, settings: SettingsDep) -> LoginResult:
    tokens, user = await AuthService(session, settings).login_with_telegram(
        body, body.signed_fields(), body.hash
    )
    return _login_result(tokens, user)


@router.post("/token-login")
async def token_login(body: TokenLogin, session: SessionDep, settings: SettingsDep) -> LoginResult:
    tokens, user = await AuthService(session, settings).login_with_link_token(body.token)
    return _login_result(tokens, user)


@router.post("/refresh", response_model=TokenPairRead)
async def refresh(body: RefreshRequest, session: SessionDep, settings: SettingsDep) -> TokenPair:
    return await AuthService(session, settings).refresh(body.refresh_token)


@router.get("/me", response_model=UserRead)
async def me(user: CurrentUser) -> User:
    return user


@router.patch("/me", response_model=UserRead)
async def update_me(body: UserUpdate, user: CurrentUser, session: SessionDep) -> User:
    return await UserService(session).update_preferences(
        user, timezone=body.timezone, default_currency=body.default_currency
    )
