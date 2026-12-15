from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.api.v1.schemas.categories import CategoryRead
from app.db.models import ExpenseSource, ReceiptStatus
from app.repositories.expenses import ExpenseFilters, ExpenseSort

# Money: NUMERIC(12,2); Pydantic serialises Decimal as a JSON string
Amount = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
Merchant = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class ExpenseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Amount = Field(examples=["250.00"])
    currency: Currency | None = Field(
        default=None, description="The user's default currency if omitted", examples=["UAH"]
    )
    category_id: int | None = Field(default=None, examples=[1])
    spent_at: AwareDatetime | None = Field(
        default=None, description="Now if omitted", examples=["2026-12-12T12:19:00+01:00"]
    )
    merchant: Merchant | None = Field(default=None, examples=["Сільпо"])
    note: Note | None = Field(default=None, examples=["кава"])


class ExpenseUpdate(BaseModel):
    """Only the fields present are changed."""

    model_config = ConfigDict(extra="forbid")

    amount: Amount | None = Field(default=None, examples=["6.35"])
    currency: Currency | None = Field(default=None, examples=["EUR"])
    category_id: int | None = Field(default=None, examples=[1])
    spent_at: AwareDatetime | None = None
    merchant: Merchant | None = Field(default=None, examples=["Lidl"])
    note: Note | None = None

    @model_validator(mode="after")
    def _required_fields_cannot_be_cleared(self) -> Self:
        for field in ("amount", "currency", "spent_at"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class ExpenseFilterParams(BaseModel):
    """Filters shared by the list and the CSV export."""

    date_from: AwareDatetime | None = Field(default=None, description="Inclusive")
    date_to: AwareDatetime | None = Field(default=None, description="Exclusive")
    category_id: list[int] = Field(default_factory=list, description="Any of these")
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    source: ExpenseSource | None = None
    q: str | None = Field(default=None, max_length=100, description="In merchant or note")
    sort: ExpenseSort = ExpenseSort.SPENT_AT_DESC

    def filters(self) -> ExpenseFilters:
        return ExpenseFilters(
            date_from=self.date_from,
            date_to=self.date_to,
            category_ids=self.category_id,
            min_amount=self.min_amount,
            max_amount=self.max_amount,
            source=self.source,
            q=self.q,
        )


class ExpenseListParams(ExpenseFilterParams):
    page: int = Field(default=1, ge=1, le=1_000_000)
    size: int = Field(default=20, ge=1, le=100)


class ExpenseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    amount: Decimal = Field(examples=["6.35"])
    currency: str = Field(examples=["EUR"])
    amount_base: Decimal | None = Field(
        description="The amount in the user's default currency at the rate of the day it was "
        "spent; null while there is no rate yet",
        examples=["262.15"],
    )
    spent_at: datetime
    merchant: str | None = Field(examples=["Lidl"])
    note: str | None
    source: ExpenseSource
    category: CategoryRead | None
    receipt_id: int | None
    created_at: datetime
    updated_at: datetime


class ReceiptItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    position: int
    name: str = Field(examples=["Kuracie prsia XXL"])
    quantity: Decimal = Field(examples=["1.414"])
    unit_price: Decimal | None = Field(examples=["4.49"])
    total: Decimal = Field(examples=["6.35"])
    category_id: int | None


class ExpenseReceiptRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: ReceiptStatus
    original_filename: str | None
    mime_type: str
    fiscal_number: str | None
    items: list[ReceiptItemRead]


class ExpenseDetail(ExpenseRead):
    receipt: ExpenseReceiptRead | None


class ExpensePage(BaseModel):
    items: list[ExpenseRead]
    total: int
    page: int
    size: int
