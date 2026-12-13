"""Create the default (system) categories. Safe to run repeatedly."""

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.engine import create_engine
from app.db.session import create_sessionmaker
from app.repositories.categories import CategoryRepository

DEFAULT_CATEGORIES = [
    {"name": name, "icon": icon, "color": color}
    for name, icon, color in (
        ("Продукти", "🛒", "#4CAF50"),
        ("Кафе та ресторани", "🍽", "#FF7043"),
        ("Транспорт", "🚕", "#FFCA28"),
        ("Пальне", "⛽", "#8D6E63"),
        ("Житло та комуналка", "🏠", "#5C6BC0"),
        ("Здоров'я", "💊", "#EF5350"),
        ("Одяг", "👕", "#AB47BC"),
        ("Розваги", "🎬", "#EC407A"),
        ("Підписки", "📱", "#29B6F6"),
        ("Подарунки", "🎁", "#26A69A"),
        ("Освіта", "📚", "#7E57C2"),
        ("Інше", "📦", "#90A4AE"),
    )
]


async def seed_categories(session: AsyncSession) -> int:
    return await CategoryRepository(session).add_system(DEFAULT_CATEGORIES)


async def main() -> None:
    engine = create_engine(get_settings().database_url)
    async with create_sessionmaker(engine)() as session, session.begin():
        added = await seed_categories(session)
    await engine.dispose()
    print(f"Added {added} system categories")


if __name__ == "__main__":
    asyncio.run(main())
