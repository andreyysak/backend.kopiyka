from sqlalchemy import ForeignKey, String, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin


class Category(IdMixin, Base):
    __tablename__ = "categories"
    __table_args__ = (
        # NULLS NOT DISTINCT: system categories (user_id IS NULL) are unique by name too
        UniqueConstraint("user_id", "name", postgresql_nulls_not_distinct=True),
    )

    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(100))
    icon: Mapped[str | None] = mapped_column(String(16))
    color: Mapped[str | None] = mapped_column(String(7))
    is_archived: Mapped[bool] = mapped_column(server_default=false())

    @property
    def is_system(self) -> bool:
        return self.user_id is None
