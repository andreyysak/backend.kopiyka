"""Turns a claimed receipt into data."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Receipt
from app.receipts.errors import RecognitionError


async def recognise(session: AsyncSession, receipt: Receipt, data: bytes) -> None:
    """No extractors yet: QR (KOP-32) and OCR (KOP-33) plug in here."""
    raise RecognitionError("not_recognized")
