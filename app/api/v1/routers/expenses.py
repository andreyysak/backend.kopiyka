from typing import Annotated

from fastapi import APIRouter, Query, status
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentUser, SessionDep
from app.api.v1.schemas.expenses import (
    ExpenseCreate,
    ExpenseDetail,
    ExpenseFilterParams,
    ExpenseListParams,
    ExpensePage,
    ExpenseRead,
    ExpenseUpdate,
)
from app.db.models import Expense
from app.services.expenses import ExpenseService
from app.services.export import csv_chunks

router = APIRouter(prefix="/expenses", tags=["expenses"])


@router.get("", name="list")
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


@router.post("", response_model=ExpenseDetail, status_code=status.HTTP_201_CREATED, name="create")
async def create_expense(body: ExpenseCreate, user: CurrentUser, session: SessionDep) -> Expense:
    return await ExpenseService(session).create(user, **body.model_dump())


# Declared before "/{expense_id}", which would otherwise capture this path
@router.get(
    "/export.csv",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
async def export_csv(
    params: Annotated[ExpenseFilterParams, Query()], user: CurrentUser, session: SessionDep
) -> StreamingResponse:
    # Rows are read here: the database session is closed before the body is streamed
    expenses = await ExpenseService(session).list_all(user.id, params.filters(), sort=params.sort)
    return StreamingResponse(
        csv_chunks(expenses, user.timezone),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="expenses.csv"'},
    )


@router.get("/{expense_id}", response_model=ExpenseDetail, name="get")
async def get_expense(expense_id: int, user: CurrentUser, session: SessionDep) -> Expense:
    return await ExpenseService(session).get(user.id, expense_id)


@router.patch("/{expense_id}", response_model=ExpenseDetail, name="update")
async def update_expense(
    expense_id: int, body: ExpenseUpdate, user: CurrentUser, session: SessionDep
) -> Expense:
    return await ExpenseService(session).update(user.id, expense_id, body.changes())


@router.delete("/{expense_id}", status_code=status.HTTP_204_NO_CONTENT, name="delete")
async def delete_expense(expense_id: int, user: CurrentUser, session: SessionDep) -> None:
    await ExpenseService(session).delete(user.id, expense_id)
