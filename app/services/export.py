"""Expenses as CSV for spreadsheets: UTF-8 with BOM, `;` separated, comma decimals."""

import csv
import io
from collections.abc import Iterable, Iterator
from zoneinfo import ZoneInfo

from app.db.models import Expense, ExpenseSource

HEADER = ["Дата", "Сума", "Валюта", "Категорія", "Магазин", "Нотатка", "Джерело"]
SOURCES = {
    ExpenseSource.MANUAL_BOT: "Бот",
    ExpenseSource.MANUAL_WEB: "Веб",
    ExpenseSource.RECEIPT: "Чек",
    ExpenseSource.BANK: "Банк",
}


def _text(value: str | None) -> str:
    """Stop spreadsheets from running a merchant or note as a formula (CSV injection)."""
    if value and value[0] in "=+-@\t\r":
        return f"'{value}"
    return value or ""


def csv_chunks(expenses: Iterable[Expense], timezone: str) -> Iterator[str]:
    """One chunk per row. Expenses need their category loaded; dates are in `timezone`."""
    zone = ZoneInfo(timezone)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")

    def line(row: list[str]) -> str:
        buffer.seek(0)
        buffer.truncate()
        writer.writerow(row)
        return buffer.getvalue()

    yield "﻿" + line(HEADER)  # the BOM tells Excel the file is UTF-8
    for expense in expenses:
        yield line(
            [
                expense.spent_at.astimezone(zone).strftime("%Y-%m-%d %H:%M"),
                str(expense.amount).replace(".", ","),
                expense.currency,
                _text(expense.category.name if expense.category else None),
                _text(expense.merchant),
                _text(expense.note),
                SOURCES[expense.source],
            ]
        )
