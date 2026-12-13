from datetime import datetime
from decimal import Decimal

import pytest

from app.receipts.extractors.base import ExtractedItem, ExtractedReceipt
from app.services.categorizer import guess_name
from app.services.recognition import merge

MOMENT = datetime(2026, 12, 12, 11, 30)
MILK = ExtractedItem(name="Молоко", total=Decimal(10))


def test_qr_wins_for_what_it_holds_and_ocr_adds_the_rest() -> None:
    qr = ExtractedReceipt(
        total=Decimal("780.00"), purchased_at=MOMENT, currency="UAH", fiscal_number="1-2",
        confidence=1.0,
    )  # fmt: skip
    ocr = ExtractedReceipt(
        total=Decimal("780.90"), merchant="АТБ", items=[MILK], confidence=0.5, raw_text="text"
    )

    merged, source = merge({"qr": qr, "ocr": ocr})

    assert (source, merged.total, merged.purchased_at, merged.fiscal_number) == (
        "qr",
        Decimal("780.00"),
        MOMENT,
        "1-2",
    )
    assert (merged.merchant, merged.items, merged.confidence) == ("АТБ", [MILK], 1.0)


def test_qr_without_a_total_leaves_it_to_ocr() -> None:
    qr = ExtractedReceipt(fiscal_number="O-1", currency="EUR", confidence=0.5)
    ocr = ExtractedReceipt(total=Decimal("6.35"), purchased_at=MOMENT, confidence=0.9)

    merged, source = merge({"qr": qr, "ocr": ocr})

    assert (source, merged.total, merged.currency, merged.fiscal_number, merged.confidence) == (
        "ocr",
        Decimal("6.35"),
        "EUR",
        "O-1",
        0.9,
    )


@pytest.mark.parametrize(
    ("merchant", "items", "category"),
    [
        ("Lidl", [], "Продукти"),
        ("АЗС WOG", [], "Пальне"),
        ("Аптека доброго дня", [], "Здоров'я"),
        (None, ["Молоко 2,5%", "Хліб", "Мазь"], "Продукти"),
        ("Невідомий", ["Бензин А-95"], "Пальне"),
        ("Невідомий", ["Щось"], "Інше"),
        (None, [], "Інше"),
    ],
)
def test_category_guess(merchant: str | None, items: list[str], category: str) -> None:
    assert guess_name(merchant, items) == category
