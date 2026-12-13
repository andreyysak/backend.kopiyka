from datetime import datetime
from decimal import Decimal
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.schemas.expenses import Amount, ReceiptItemRead
from app.db.models import Receipt, ReceiptSource, ReceiptStatus


class ReceiptRead(BaseModel):
    id: int
    status: ReceiptStatus
    source: ReceiptSource
    original_filename: str | None = Field(examples=["receipt.jpg"])
    mime_type: str = Field(examples=["image/jpeg"])
    size_bytes: int
    created_at: datetime
    processed_at: datetime | None
    error_message: str | None = Field(examples=["not_a_receipt"])
    merchant: str | None = Field(examples=["Lidl"])
    total: Decimal | None = Field(examples=["6.35"])
    currency: str | None = Field(examples=["EUR"])
    purchased_at: datetime | None
    fiscal_number: str | None
    confidence: float | None = Field(description="0..1; below 0.9 the result is worth a check")
    duplicate_of: int | None = Field(description="Receipt id, when status is duplicate")
    expense_id: int | None
    items: list[ReceiptItemRead]

    @classmethod
    def of(cls, receipt: Receipt, expense_id: int | None) -> Self:
        """The raw recognised text stays on the server."""
        payload = receipt.raw_payload or {}
        return cls(
            id=receipt.id,
            status=receipt.status,
            source=receipt.source,
            original_filename=receipt.original_filename,
            mime_type=receipt.mime_type,
            size_bytes=receipt.size_bytes,
            created_at=receipt.created_at,
            processed_at=receipt.processed_at,
            error_message=receipt.error_message,
            merchant=receipt.parsed_merchant,
            total=receipt.parsed_total,
            currency=receipt.parsed_currency,
            purchased_at=receipt.parsed_at,
            fiscal_number=receipt.fiscal_number,
            confidence=payload.get("confidence"),
            duplicate_of=payload.get("duplicate_of"),
            expense_id=expense_id,
            items=[ReceiptItemRead.model_validate(item) for item in receipt.items],
        )


class UploadedReceipt(ReceiptRead):
    is_duplicate: bool = Field(description="This file was uploaded before")


class ReceiptPage(BaseModel):
    items: list[ReceiptRead]
    total: int
    page: int
    size: int


class ReceiptConfirm(BaseModel):
    """Corrections applied to the expense while confirming; all optional."""

    model_config = ConfigDict(extra="forbid")

    amount: Amount | None = Field(default=None, examples=["6.35"])
    category_id: int | None = Field(default=None, examples=[1])
