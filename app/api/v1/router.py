"""Aggregates all `/api/v1` routers."""

from typing import Any

from fastapi import APIRouter

from app.api.v1.routers import analytics, auth, budgets, categories, expenses, receipts
from app.api.v1.schemas.errors import ErrorResponse

# Replaces FastAPI's default 422 schema, which does not match our error format
ERRORS: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorResponse} for status in (401, 403, 404, 409, 422)
}

api_router = APIRouter(prefix="/api/v1", responses=ERRORS)
api_router.include_router(auth.router)
api_router.include_router(budgets.router)
api_router.include_router(analytics.router)
api_router.include_router(categories.router)
api_router.include_router(expenses.router)
api_router.include_router(receipts.router)
