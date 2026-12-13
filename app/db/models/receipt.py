import enum
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Enum,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdMixin, TimestampMixin


class ReceiptStatus(enum.StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    PARSED = "parsed"
    CONFIRMED = "confirmed"
    FAILED = "failed"
    DUPLICATE = "duplicate"


class ReceiptSource(enum.StrEnum):
    TELEGRAM = "telegram"
    WEB = "web"


class ReceiptExtractorName(enum.StrEnum):
    QR = "qr"
    OCR = "ocr"
    MANUAL = "manual"


def _values(enum_class: type[enum.StrEnum]) -> list[str]:
    return [member.value for member in enum_class]


class Receipt(IdMixin, TimestampMixin, Base):
    __tablename__ = "receipts"
    __table_args__ = (
        UniqueConstraint("user_id", "sha256"),
        # NULLs stay distinct: receipts without a fiscal number never collide
        UniqueConstraint("user_id", "fiscal_number"),
        Index(None, "status", "created_at"),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[ReceiptStatus] = mapped_column(
        Enum(ReceiptStatus, name="receipt_status", values_callable=_values),
        server_default=ReceiptStatus.PENDING.value,
    )
    source: Mapped[ReceiptSource] = mapped_column(
        Enum(ReceiptSource, name="receipt_source", values_callable=_values)
    )

    storage_key: Mapped[str] = mapped_column(String(255))
    original_filename: Mapped[str | None] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64), index=True)

    tg_file_id: Mapped[str | None] = mapped_column(String(255))
    tg_file_unique_id: Mapped[str | None] = mapped_column(String(64))
    tg_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    tg_message_id: Mapped[int | None] = mapped_column(BigInteger)
    # The bot's "processing" reply, later edited into the result
    tg_reply_message_id: Mapped[int | None] = mapped_column(BigInteger)

    extractor: Mapped[ReceiptExtractorName | None] = mapped_column(
        Enum(ReceiptExtractorName, name="receipt_extractor", values_callable=_values)
    )
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    parsed_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    parsed_currency: Mapped[str | None] = mapped_column(String(3))
    parsed_merchant: Mapped[str | None] = mapped_column(String(255))
    parsed_at: Mapped[datetime | None]  # purchase date printed on the receipt
    fiscal_number: Mapped[str | None] = mapped_column(String(64))

    error_message: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    next_attempt_at: Mapped[datetime | None]  # not before this, after a temporary failure
    processed_at: Mapped[datetime | None]

    items: Mapped[list["ReceiptItem"]] = relationship(
        order_by="ReceiptItem.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )


class ReceiptItem(IdMixin, Base):
    __tablename__ = "receipt_items"

    receipt_id: Mapped[int] = mapped_column(
        ForeignKey("receipts.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    name: Mapped[str] = mapped_column(String(255))
    quantity: Mapped[Decimal] = mapped_column(Numeric(10, 3), server_default=text("1"))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL")
    )
