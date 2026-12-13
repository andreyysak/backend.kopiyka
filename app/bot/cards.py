"""The message that shows a receipt: its text and buttons depend on where it stands."""

from collections.abc import Sequence
from decimal import Decimal

from aiogram.types import InlineKeyboardMarkup
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.formatting import summary
from app.bot.keyboards.receipts import keyboard
from app.db.models import Expense, Receipt, ReceiptItem, ReceiptStatus, User
from app.repositories.receipts import ReceiptRepository
from app.services.expenses import ExpenseService

SHOWN_ITEMS = 8
MESSAGE_LIMIT = 4096
CHECK_BELOW = 0.9  # confidence under which the user is asked to look at the figures

PROCESSING = "⏳ Обробляю чек..."
FAILURES = {
    "not_a_receipt": "це не схоже на чек",
    "total_not_found": "не знайшов суму",
}
FILE_TIP = "Порада: надішли фото «як файл», без стиснення, і весь чек у кадрі."

Card = tuple[str, InlineKeyboardMarkup | None]


def _item(item: ReceiptItem) -> str:
    name = item.name if len(item.name) <= 40 else item.name[:39] + "…"
    if item.quantity != 1:
        name += f" ×{item.quantity.normalize():f}".replace(".", ",")
    return f"• {name} — {_amount(item.total)}"


def _amount(value: Decimal) -> str:
    return f"{value:,.2f}".replace(",", " ").replace(".", ",")


def items_text(items: Sequence[ReceiptItem], shown: int | None) -> str:
    """At most `shown` lines, and never more than a message can carry."""
    lines: list[str] = []
    length = 0
    for item in items[:shown]:
        line = _item(item)
        if length + len(line) > MESSAGE_LIMIT - 500:  # room for the header
            break
        lines.append(line)
        length += len(line) + 1
    if rest := len(items) - len(lines):
        lines.append(f"… ще позицій: {rest}")
    return "\n".join(lines)


async def _expense(session: AsyncSession, user: User, receipt_id: int) -> Expense | None:
    expense_id = (await ReceiptRepository(session).expense_ids([receipt_id])).get(receipt_id)
    return await ExpenseService(session).get(user.id, expense_id) if expense_id else None


async def receipt_card(
    session: AsyncSession, user: User, receipt: Receipt, *, all_items: bool = False
) -> Card:
    """`receipt` must have its items loaded."""
    if receipt.status in (ReceiptStatus.PENDING, ReceiptStatus.PROCESSING):
        return PROCESSING, None

    if receipt.status == ReceiptStatus.FAILED:
        reason = FAILURES.get(receipt.error_message or "", "щось пішло не так")
        text = f"😕 Не вдалося розпізнати чек: {reason}.\n\n{FILE_TIP}"
        buttons = [("🔁 Спробувати ще", "retry"), ("✍️ Ввести вручну", "manual")]
        return text, keyboard(receipt.id, buttons)

    if receipt.status == ReceiptStatus.DUPLICATE:
        text = "☝️ Цей чек вже додано."
        original = (receipt.raw_payload or {}).get("duplicate_of")
        if original and (expense := await _expense(session, user, original)):
            text += "\n\n" + summary(expense, user.timezone)
        return text, None

    expense = await _expense(session, user, receipt.id)
    if expense is None:
        return "🗑 Витрату цього чека видалено.", None

    text = summary(expense, user.timezone)
    if receipt.items:
        text += "\n\n" + items_text(receipt.items, None if all_items else SHOWN_ITEMS)
    confirmed = receipt.status == ReceiptStatus.CONFIRMED
    if confirmed:
        text += "\n\n✅ Підтверджено"
    elif (receipt.raw_payload or {}).get("confidence", 1.0) < CHECK_BELOW:
        text += "\n\n⚠️ Перевір суму й дату: прочиталось не все."
    markup = keyboard(
        receipt.id,
        [] if confirmed else [("✅ Підтвердити", "confirm")],
        [("🏷 Категорія", "categories")],
        [("✏️ Сума", "amount"), ("📅 Дата", "date")],
        [("📋 Усі позиції", "items")] if len(receipt.items) > SHOWN_ITEMS else [],
        [("🗑 Видалити", "delete")],
    )
    return text, markup
