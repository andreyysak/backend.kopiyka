"""Which category an expense belongs to: the user's own choice first, then simple rules."""

import re
from collections import Counter
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.categories import CategoryRepository
from app.repositories.merchant_rules import MerchantRuleRepository

FALLBACK = "Інше"

_MERCHANTS = {
    "Продукти": r"атб|сільпо|silpo|novus|новус|ашан|lidl|coop jednota|tesco|billa|kaufland"
    r"|biedronka|[żz]abka|фора|varus|метро",
    "Пальне": r"\bwog\b|\bokko\b|окко|\bsocar\b|\bupg\b|shell|orlen|slovnaft|omv",
    "Здоров'я": r"аптека|apteka|lek[áa]r[eň]|pharm",
    "Кафе та ресторани": r"mcdonald|макдональд|kfc|кав'ярня|ресторан|cafe|kaviare",
}
_ITEMS = {
    "Пальне": r"а-9[25]|\bдп\b|бензин|дизель|\bnafta\b|benz[íi]n|diesel",
    "Здоров'я": r"табл|капс|\bмазь\b|сироп|tbl\b|\bcps\b",
    "Продукти": r"молок|хліб|сир|м'яс|ковбас|овоч|фрукт|яйц|mlieko|chlieb|mäso|maso|syr\b"
    r"|jogurt|kuracie|mleko|chleb|steak|coca.cola|v[íi]no|вода",
}


def merchant_key(merchant: str) -> str:
    return " ".join(merchant.casefold().split())[:255]


def guess_name(merchant: str | None, item_names: Sequence[str]) -> str:
    """Category by the shop, otherwise by what most of the recognised goods are."""
    if merchant:
        for category, pattern in _MERCHANTS.items():
            if re.search(pattern, merchant, re.IGNORECASE):
                return category
    votes: Counter[str] = Counter()
    for name in item_names:
        for category, pattern in _ITEMS.items():
            if re.search(pattern, name, re.IGNORECASE):
                votes[category] += 1
                break
    return votes.most_common(1)[0][0] if votes else FALLBACK


class Categorizer:
    def __init__(self, session: AsyncSession) -> None:
        self.rules = MerchantRuleRepository(session)
        self.categories = CategoryRepository(session)

    async def learned(self, user_id: int, merchant: str | None) -> int | None:
        if not merchant:
            return None
        return await self.rules.category_for(user_id, merchant_key(merchant))

    async def remember(self, user_id: int, merchant: str | None, category_id: int) -> None:
        if merchant:
            await self.rules.remember(user_id, merchant_key(merchant), category_id)

    async def choose(
        self, user_id: int, merchant: str | None, item_names: Sequence[str] = ()
    ) -> int | None:
        if category_id := await self.learned(user_id, merchant):
            return category_id
        visible = await self.categories.list_for_user(user_id)
        system = {category.name: category.id for category in visible if category.is_system}
        return system.get(guess_name(merchant, item_names)) or system.get(FALLBACK)
