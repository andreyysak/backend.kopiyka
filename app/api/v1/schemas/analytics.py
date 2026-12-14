from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.repositories.analytics import Bucket, CategoryTotal, ItemTotal, MerchantTotal
from app.services.analytics import Summary


class PeriodRead(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    date_from: date = Field(alias="from")
    date_to: date = Field(alias="to", description="The last day, included")


class SummaryRead(BaseModel):
    """Money is a string with two decimals, in the user's default currency only."""

    period: PeriodRead
    total: Decimal = Field(examples=["15430.20"])
    currency: str = Field(examples=["UAH"])
    count: int = Field(examples=[87])
    avg_expense: Decimal = Field(examples=["177.36"])
    receipts_count: int = Field(examples=[41])
    previous_total: Decimal = Field(
        examples=["13210.00"],
        description="The period before; while the period is running, only the same stretch of it",
    )
    change_pct: float | None = Field(examples=[16.8], description="null: nothing to compare with")
    daily_avg: Decimal = Field(examples=["497.75"], description="Over the days that have begun")
    forecast_month_total: Decimal | None = Field(
        examples=["16200.00"], description="Only for the running month, otherwise null"
    )

    @classmethod
    def of(cls, summary: Summary) -> "SummaryRead":
        return cls(
            period=PeriodRead(date_from=summary.date_from, date_to=summary.date_to),
            total=summary.total,
            currency=summary.currency,
            count=summary.count,
            avg_expense=summary.avg_expense,
            receipts_count=summary.receipts_count,
            previous_total=summary.previous_total,
            change_pct=None if summary.change_pct is None else float(summary.change_pct),
            daily_avg=summary.daily_avg,
            forecast_month_total=summary.forecast_month_total,
        )


class CategoryShare(BaseModel):
    category_id: int | None = Field(description="null: expenses without a category")
    name: str = Field(examples=["Продукти"])
    icon: str | None = Field(examples=["🛒"])
    color: str | None = Field(examples=["#4CAF50"])
    total: Decimal = Field(examples=["6200.00"])
    share: float = Field(examples=[0.4], description="Part of the whole, 0..1")
    count: int = Field(examples=[31])

    @classmethod
    def list_of(cls, rows: Sequence[CategoryTotal]) -> list["CategoryShare"]:
        whole = sum((row.total for row in rows), Decimal(0))
        return [
            cls(
                category_id=row.category_id,
                name=row.name or "Без категорії",
                icon=row.icon,
                color=row.color,
                total=row.total,
                share=round(float(row.total / whole), 4),
                count=row.count,
            )
            for row in rows
        ]


class BucketRead(BaseModel):
    bucket: date = Field(description="The day, the Monday of the week or the 1st of the month")
    total: Decimal = Field(examples=["820.00"])
    count: int = Field(examples=[5])

    @classmethod
    def list_of(cls, rows: Sequence[Bucket]) -> list["BucketRead"]:
        return [cls(bucket=row.start, total=row.total, count=row.count) for row in rows]


class MerchantRead(BaseModel):
    merchant: str = Field(examples=["АТБ"])
    total: Decimal = Field(examples=["4200.50"])
    visits: int = Field(examples=[12])
    avg_check: Decimal = Field(examples=["350.04"])

    @classmethod
    def list_of(cls, rows: Sequence[MerchantTotal]) -> list["MerchantRead"]:
        return [
            cls(
                merchant=row.merchant,
                total=row.total,
                visits=row.visits,
                avg_check=(row.total / row.visits).quantize(Decimal("0.01"), ROUND_HALF_UP),
            )
            for row in rows
        ]


class ItemRead(BaseModel):
    name: str = Field(examples=["Молоко 2,5%"])
    total: Decimal = Field(examples=["312.00"])
    quantity: Decimal = Field(examples=["8.000"])
    count: int = Field(examples=[6], description="Receipt lines with this item")

    @classmethod
    def list_of(cls, rows: Sequence[ItemTotal]) -> list["ItemRead"]:
        return [
            cls(name=row.name, total=row.total, quantity=row.quantity, count=row.count)
            for row in rows
        ]
