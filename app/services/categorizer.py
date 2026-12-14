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
# What people write in a manual expense
_NOTES = {
    "Кафе та ресторани": r"кава|кофе|обід|вечеря|сніданок|піца|суші|бургер|coffee",
    "Продукти": r"продукт|хліб|молоко|овоч|фрукт",
    "Транспорт": r"таксі|uber|bolt|метро|автобус|трамвай|поїзд|квиток",
    "Пальне": r"бензин|дизель|пальне|заправк",
    "Житло та комуналка": r"оренда|комуналк|світло|інтернет|квартплат",
    "Здоров'я": r"аптека|ліки|лікар|стоматолог|аналізи",
    "Одяг": r"одяг|взуття|куртка|кросівк|футболк|джинс",
    "Розваги": r"\bкіно|театр|концерт|steam",
    "Підписки": r"netflix|spotify|youtube|icloud|підписк|chatgpt",
    "Подарунки": r"подарун|квіти",
    "Освіта": r"книг|курс|навчання|репетитор",
}


def guess_from_note(note: str) -> str | None:
    """The first keyword or known shop in the note, as a category name."""
    found = [
        (match.start(), category)
        for table in (_NOTES, _MERCHANTS)
        for category, pattern in table.items()
        if (match := re.search(rf"(?<!\w)(?:{pattern})", note, re.IGNORECASE))
    ]
    return min(found)[1] if found else None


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

    async def choose_for_note(self, user_id: int, note: str | None) -> int | None:
        """For a manual expense: what the user chose for this note before, a category
        named in it, a keyword."""
        if category_id := await self.learned(user_id, note):
            return category_id
        visible = await self.categories.list_for_user(user_id)
        by_name = {category.name: category.id for category in visible}
        if note:
            for name, category_id in by_name.items():
                if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", note, re.IGNORECASE):
                    return category_id
            if category_id := by_name.get(guess_from_note(note) or ""):
                return category_id
        return by_name.get(FALLBACK)
