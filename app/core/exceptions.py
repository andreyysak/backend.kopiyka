"""Domain exceptions. Services raise these; global handlers render them."""

from typing import Any


class AppError(Exception):
    status_code: int = 400
    default_code: str = "app_error"
    default_message: str = "Помилка запиту"

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.code = code or self.default_code
        self.details = details or {}
        super().__init__(self.message)


class UnauthorizedError(AppError):
    status_code = 401
    default_code = "unauthorized"
    default_message = "Потрібна авторизація"


class NotFoundError(AppError):
    status_code = 404
    default_code = "not_found"
    default_message = "Не знайдено"


class PermissionDeniedError(AppError):
    status_code = 403
    default_code = "permission_denied"
    default_message = "Недостатньо прав"


class ValidationError(AppError):
    status_code = 422
    default_code = "validation_error"
    default_message = "Некоректні дані"


class ConflictError(AppError):
    status_code = 409
    default_code = "conflict"
    default_message = "Конфлікт даних"


class TooManyRequestsError(AppError):
    status_code = 429
    default_code = "too_many_requests"
    default_message = "Забагато запитів"
