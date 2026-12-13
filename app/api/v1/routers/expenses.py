from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, SessionDep
from app.api.v1.schemas.expenses import (
    ExpenseCreate,
    ExpenseDetail,
    ExpenseListParams,
    ExpensePage,
    ExpenseRead,
    ExpenseUpdate,
)
from app.db.models import Expense
from app.services.expenses import ExpenseService

router = APIRouter(prefix="/expenses", tags=["expenses"])


@router.get("")
async def list_expenses(
    params: Annotated[ExpenseListParams, Query()], user: CurrentUser, session: SessionDep
) -> ExpensePage:
    items, total = await ExpenseService(session).search(
        user.id, params.filters(), sort=params.sort, page=params.page, size=params.size
    )
    return ExpensePage(
        items=[ExpenseRead.model_validate(item) for item in items],
        total=total,
        page=params.page,
        size=params.size,
    )


@router.post("", response_model=ExpenseDetail, status_code=status.HTTP_201_CREATED)
async def create_expense(body: ExpenseCreate, user: CurrentUser, session: SessionDep) -> Expense:
    return await ExpenseService(session).create(user, **body.model_dump())


@router.get("/{expense_id}", response_model=ExpenseDetail)
async def get_expense(expense_id: int, user: CurrentUser, session: SessionDep) -> Expense:
    return await ExpenseService(session).get(user.id, expense_id)


@router.patch("/{expense_id}", response_model=ExpenseDetail)
async def update_expense(
    expense_id: int, body: ExpenseUpdate, user: CurrentUser, session: SessionDep
) -> Expense:
    return await ExpenseService(session).update(user.id, expense_id, body.changes())


@router.delete("/{expense_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_expense(expense_id: int, user: CurrentUser, session: SessionDep) -> None:
    await ExpenseService(session).delete(user.id, expense_id)
