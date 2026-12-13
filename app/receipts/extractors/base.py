"""What any extractor returns. Fields it could not read stay None."""

from datetime import datetime
from decimal import Decimal
from typing import Protocol

from pydantic import BaseModel, Field


class ExtractedItem(BaseModel):
    name: str
    quantity: Decimal = Decimal(1)
    unit_price: Decimal | None = None
    total: Decimal


class ExtractedReceipt(BaseModel):
    merchant: str | None = None
    # Local time printed on the receipt; naive when the country is unknown
    purchased_at: datetime | None = None
    total: Decimal | None = None
    currency: str | None = None  # ISO 4217
    items: list[ExtractedItem] = Field(default_factory=list)
    fiscal_number: str | None = Field(default=None, max_length=64)
    confidence: float = Field(default=0.0, ge=0, le=1)  # how much to trust the read values
    raw_text: str | None = None  # kept for debugging and re-parsing


class ReceiptExtractor(Protocol):
    name: str

    async def extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        """None: this extractor has nothing to say about the file (not an error)."""
        ...
