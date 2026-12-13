"""Turns a claimed receipt into an expense: every extractor, then one merged result."""

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Receipt
from app.receipts.extractors.base import ReceiptExtractor
from app.services.recognition import RecognitionService


class RecognitionPipeline:
    def __init__(self, extractors: Sequence[ReceiptExtractor]) -> None:
        self.extractors = extractors

    async def __call__(self, session: AsyncSession, receipt: Receipt, data: bytes) -> None:
        results = {}
        for extractor in self.extractors:
            if found := await extractor.extract(data, receipt.mime_type):
                results[extractor.name] = found
        await RecognitionService(session).apply(receipt, results)
