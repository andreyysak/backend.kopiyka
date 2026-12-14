from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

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
