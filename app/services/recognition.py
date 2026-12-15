"""From what the extractors read to an expense with line items."""

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    Expense,
    ExpenseSource,
    Receipt,
    ReceiptExtractorName,
    ReceiptItem,
    ReceiptStatus,
    User,
)
from app.receipts.errors import RecognitionError
from app.receipts.extractors.base import ExtractedReceipt
from app.services.categorizer import Categorizer
from app.services.currency import CurrencyService
from app.services.matching import PurchaseMatcher

# Column limits: anything larger is a misreading, not a purchase
MAX_AMOUNT = Decimal("9999999999.99")
MAX_QUANTITY = Decimal("9999999.999")


def merge(results: dict[str, ExtractedReceipt]) -> tuple[ExtractedReceipt, str]:
    """One result out of several and the name of the extractor that supplied the total.

    A QR code is exact, so it wins for whatever it contains; OCR adds the rest.
    """
    qr, ocr = results.get("qr"), results.get("ocr")
    if qr is None or ocr is None:
        name, only = next(iter(results.items()))
        return only, name
    source = "qr" if qr.total is not None else "ocr"
    return (
        ExtractedReceipt(
            merchant=qr.merchant or ocr.merchant,
            purchased_at=qr.purchased_at or ocr.purchased_at,
            total=qr.total if qr.total is not None else ocr.total,
            currency=qr.currency or ocr.currency,
            items=qr.items or ocr.items,
            fiscal_number=qr.fiscal_number or ocr.fiscal_number,
            confidence=qr.confidence if source == "qr" else ocr.confidence,
            raw_text=ocr.raw_text,
        ),
        source,
    )


class RecognitionService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.categorizer = Categorizer(session)

    async def apply(self, receipt: Receipt, results: dict[str, ExtractedReceipt]) -> None:
        """Fill the receipt, create (or refresh) its expense and line items."""
        if not results:
            raise RecognitionError("not_a_receipt")
        found, source = merge(results)
        if found.total is None or not 0 < found.total <= MAX_AMOUNT:
            raise RecognitionError("total_not_found")
        user = await self.session.get_one(User, receipt.user_id)

        receipt.raw_payload = {
            "confidence": found.confidence,
            **{name: result.model_dump(mode="json") for name, result in results.items()},
        }
        receipt.extractor = ReceiptExtractorName(source)
        receipt.parsed_total = found.total
        receipt.parsed_currency = found.currency
        receipt.parsed_merchant = found.merchant[:255] if found.merchant else None
        receipt.parsed_at = _aware(found.purchased_at, user)

        if found.fiscal_number and (original := await self._same_purchase(receipt, found)):
            receipt.status = ReceiptStatus.DUPLICATE
            receipt.raw_payload = receipt.raw_payload | {"duplicate_of": original.receipt_id}
            return
        receipt.fiscal_number = found.fiscal_number
        receipt.status = ReceiptStatus.PARSED
        await self._save_items(receipt, found)
        await self._save_expense(receipt, user, found)

    async def _same_purchase(self, receipt: Receipt, found: ExtractedReceipt) -> Expense | None:
        """The expense of another picture of this very receipt, if the user still has it."""
        other = await self.session.scalar(
            select(Receipt).where(
                Receipt.user_id == receipt.user_id,
                Receipt.fiscal_number == found.fiscal_number,
                Receipt.id != receipt.id,
            )
        )
        if other is None:
            return None
        expense = await self.session.scalar(
            select(Expense).where(Expense.receipt_id == other.id, Expense.deleted_at.is_(None))
        )
        if expense is None:  # deleted by the user: this upload takes the number over
            other.fiscal_number = None
            await self.session.flush()
        return expense

    async def _save_items(self, receipt: Receipt, found: ExtractedReceipt) -> None:
        await self.session.execute(delete(ReceiptItem).where(ReceiptItem.receipt_id == receipt.id))
        items = [
            item
            for item in found.items
            if abs(item.total) <= MAX_AMOUNT and 0 <= item.quantity <= MAX_QUANTITY
        ]
        self.session.add_all(
            ReceiptItem(
                receipt_id=receipt.id,
                position=position,
                name=item.name[:255],
                quantity=item.quantity,
                unit_price=item.unit_price,
                total=item.total,
            )
            for position, item in enumerate(items, 1)
        )

    async def _save_expense(self, receipt: Receipt, user: User, found: ExtractedReceipt) -> None:
        expense = await self.session.scalar(
            select(Expense)
            .where(Expense.receipt_id == receipt.id)
            .options(selectinload(Expense.category))
        )
        assert found.total is not None
        currency = found.currency or user.default_currency
        if expense is None:
            # The same purchase may already be here as a card payment: complete it
            paid = await PurchaseMatcher(self.session).bank_expense_for_receipt(
                user.id, found.total, currency, receipt.parsed_at
            )
            if paid is not None:
                await self._complete_payment(paid, receipt, user, found)
                return
            expense = Expense(user_id=user.id, receipt_id=receipt.id, source=ExpenseSource.RECEIPT)
            self.session.add(expense)
        expense.deleted_at = None  # processing is only ever asked for by the user
        expense.amount = found.total
        # The currency printed on the receipt; the user's own only when none could be told
        expense.currency = currency
        expense.merchant = receipt.parsed_merchant
        if receipt.parsed_at:  # otherwise the database default: the upload moment
            expense.spent_at = receipt.parsed_at
        if expense.category_id is None:
            expense.category_id = await self.categorizer.choose(
                user.id, expense.merchant, [item.name for item in found.items]
            )
        await CurrencyService(self.session).apply(expense, user)
        await self.session.flush()

    async def _complete_payment(
        self, expense: Expense, receipt: Receipt, user: User, found: ExtractedReceipt
    ) -> None:
        """The bank gave the sum and the time; the receipt adds the seller and the lines."""
        expense.receipt_id = receipt.id
        expense.merchant = receipt.parsed_merchant or expense.merchant
        if expense.category_id is None:
            expense.category_id = await self.categorizer.choose(
                user.id, expense.merchant, [item.name for item in found.items]
            )
        await self.session.flush()


def _aware(moment: datetime | None, user: User) -> datetime | None:
    """A time printed without a known country is the user's local time."""
    if moment is None or moment.tzinfo:
        return moment
    return moment.replace(tzinfo=ZoneInfo(user.timezone))
