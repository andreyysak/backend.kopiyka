from collections.abc import Sequence

from fastapi import APIRouter, status

from app.api.deps import CurrentUser, SessionDep
from app.api.v1.schemas.categories import CategoryCreate, CategoryRead, CategoryUpdate
from app.db.models import Category
from app.services.categories import CategoryService

router = APIRouter(prefix="/categories", tags=["categories"])


@router.get("", response_model=list[CategoryRead], name="list")
async def list_categories(
    user: CurrentUser, session: SessionDep, include_archived: bool = False
) -> Sequence[Category]:
    return await CategoryService(session).list(user.id, include_archived=include_archived)


@router.post("", response_model=CategoryRead, status_code=status.HTTP_201_CREATED, name="create")
async def create_category(body: CategoryCreate, user: CurrentUser, session: SessionDep) -> Category:
    return await CategoryService(session).create(
        user.id, name=body.name, icon=body.icon, color=body.color
    )


@router.patch("/{category_id}", response_model=CategoryRead, name="update")
async def update_category(
    category_id: int, body: CategoryUpdate, user: CurrentUser, session: SessionDep
) -> Category:
    return await CategoryService(session).update(user.id, category_id, body.changes())


@router.delete("/{category_id}", status_code=status.HTTP_204_NO_CONTENT, name="delete")
async def delete_category(category_id: int, user: CurrentUser, session: SessionDep) -> None:
    await CategoryService(session).delete(user.id, category_id)
