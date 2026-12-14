from decimal import Decimal
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.v1.schemas.expenses import Amount, Currency
from app.db.models import BudgetPeriod, Category
from app.services.budgets import BudgetProgress, BudgetStatus


class BudgetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Amount = Field(examples=["5000.00"])
    category_id: int | None = Field(default=None, description="null: all spending")
    currency: Currency | None = Field(
        default=None, description="The user's default currency if omitted"
    )


class BudgetUpdate(BaseModel):
    """Only the fields present are changed. Another category means another budget."""

    model_config = ConfigDict(extra="forbid")

    amount: Amount | None = None
    currency: Currency | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _nothing_can_be_cleared(self) -> Self:
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class BudgetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    category_id: int | None
    amount: Decimal = Field(examples=["5000.00"])
    currency: str = Field(examples=["UAH"])
    period: BudgetPeriod
    is_active: bool


class BudgetCategory(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    icon: str | None
    color: str | None


class BudgetProgressRead(BaseModel):
    budget_id: int
    category: BudgetCategory | None = Field(description="null: the overall budget")
    currency: str
    limit: Decimal = Field(examples=["5000.00"])
    spent: Decimal = Field(examples=["4100.00"])
    remaining: Decimal = Field(examples=["900.00"], description="Negative once exceeded")
    progress: float = Field(examples=[0.82])
    status: BudgetStatus

    @classmethod
    def of(cls, item: BudgetProgress, category: Category | None) -> "BudgetProgressRead":
        return cls(
            budget_id=item.budget.id,
            category=BudgetCategory.model_validate(category) if category else None,
            currency=item.budget.currency,
            limit=item.budget.amount,
            spent=item.spent,
            remaining=item.remaining,
            progress=float(item.progress),
            status=item.status,
        )
