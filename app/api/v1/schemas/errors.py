"""The unified error body, declared so that the generated client knows its shape."""

from typing import Any

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    code: str = Field(examples=["expense_not_found"])
    message: str = Field(examples=["Витрату не знайдено"])
    details: dict[str, Any]


class ErrorResponse(BaseModel):
    error: ErrorBody
