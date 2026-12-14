from collections.abc import Sequence

from fastapi import APIRouter, status

from app.api.deps import CurrentUser, SessionDep
from app.api.v1.schemas.budgets import BudgetCreate, BudgetRead, BudgetUpdate
from app.db.models import Budget
from app.services.budgets import BudgetService

router = APIRouter(prefix="/budgets", tags=["budgets"])


@router.get("", response_model=list[BudgetRead], name="list")
async def list_budgets(user: CurrentUser, session: SessionDep) -> Sequence[Budget]:
    return await BudgetService(session).list(user.id)


@router.post("", response_model=BudgetRead, status_code=status.HTTP_201_CREATED, name="create")
async def create_budget(body: BudgetCreate, user: CurrentUser, session: SessionDep) -> Budget:
    return await BudgetService(session).create(
        user, amount=body.amount, category_id=body.category_id, currency=body.currency
    )


@router.get("/{budget_id}", response_model=BudgetRead, name="get")
async def get_budget(budget_id: int, user: CurrentUser, session: SessionDep) -> Budget:
    return await BudgetService(session).get(user.id, budget_id)


@router.patch("/{budget_id}", response_model=BudgetRead, name="update")
async def update_budget(
    budget_id: int, body: BudgetUpdate, user: CurrentUser, session: SessionDep
) -> Budget:
    return await BudgetService(session).update(user.id, budget_id, body.changes())


@router.delete("/{budget_id}", status_code=status.HTTP_204_NO_CONTENT, name="delete")
async def delete_budget(budget_id: int, user: CurrentUser, session: SessionDep) -> None:
    await BudgetService(session).delete(user.id, budget_id)
