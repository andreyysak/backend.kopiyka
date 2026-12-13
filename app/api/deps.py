"""Shared FastAPI dependencies."""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import UnauthorizedError
from app.core.security import TokenType, decode_token
from app.db.models import User
from app.db.session import get_session
from app.receipts.storage import LocalStorage, Storage
from app.services.auth import AuthService
from app.services.receipts import ReceiptService


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
# "function" scope: commit before responding, so a failed commit is not reported as success
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]

# auto_error=False: a missing token is reported in our own error format
_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: SessionDep,
    settings: SettingsDep,
) -> User:
    if credentials is None:
        raise UnauthorizedError
    user_id = decode_token(credentials.credentials, TokenType.ACCESS, settings)
    return await AuthService(session, settings).get_active_user(user_id)


CurrentUser = Annotated[User, Depends(get_current_user)]


def get_storage(settings: SettingsDep) -> Storage:
    return LocalStorage(settings.storage_dir)


StorageDep = Annotated[Storage, Depends(get_storage)]


def get_receipt_service(
    request: Request, session: SessionDep, settings: SettingsDep, storage: StorageDep
) -> ReceiptService:
    worker = getattr(request.app.state, "worker", None)  # absent in tests
    return ReceiptService(session, storage, settings, worker.wake if worker else None)


ReceiptServiceDep = Annotated[ReceiptService, Depends(get_receipt_service)]
