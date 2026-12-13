"""What a bank operation means: its currency, category and whether it is spending at all."""

from app.monobank.client import Account, Jar, StatementItem

CURRENCIES = {
    980: "UAH",
    840: "USD",
    978: "EUR",
    985: "PLN",
    203: "CZK",
    826: "GBP",
    756: "CHF",
    348: "HUF",
}

TRANSFER_MCC = 4829
CASH_MCC = frozenset({6010, 6011})  # withdrawn money is spent later, with its own receipt
PAIR_SECONDS = 60

_CATEGORY_MCC: dict[str, tuple[int | range, ...]] = {
    "Продукти": (5411, 5412, 5422, 5441, 5451, 5462, 5499, 5921),
    "Кафе та ресторани": (range(5811, 5815),),
    "Транспорт": (4111, 4112, 4121, 4131, 4784, 4789, 7523),
    "Пальне": (5541, 5542, 5983),
    "Житло та комуналка": (4814, 4900),
    "Здоров'я": (5122, 5912, 5975, 5976, 8011, 8021, 8043, 8062, 8071, 8099),
    "Одяг": (5611, 5621, 5631, 5641, 5651, 5661, 5691, 5699),
    "Розваги": (5816, 7832, 7922, 7929, 7941, range(7991, 8000)),
    "Підписки": (4899, 5815, 5817, 5818, 5968),
    "Подарунки": (5947, 5992),
    "Освіта": (5942, range(8211, 8300)),
}
FALLBACK_CATEGORY = "Інше"


def category_name(mcc: int) -> str:
    for name, codes in _CATEGORY_MCC.items():
        if any(mcc in code if isinstance(code, range) else mcc == code for code in codes):
            return name
    return FALLBACK_CATEGORY


def is_own_transfer(
    item: StatementItem,
    account_id: str,
    statements: dict[str, list[StatementItem]],
    accounts: list[Account],
    jars: list[Jar],
) -> bool:
    """Money moved between the owner's own accounts and jars is not spent."""
    if item.counter_iban and item.counter_iban in {a.iban for a in accounts}:
        return True
    if item.mcc != TRANSFER_MCC:
        return False
    if any(jar.title and f"«{jar.title}»" in item.description for jar in jars):
        return True
    # The same money arriving on another own account at the same moment
    return any(
        other.mcc == TRANSFER_MCC
        and other.operation_amount == -item.operation_amount
        and abs(other.time - item.time) <= PAIR_SECONDS
        for other_account, items in statements.items()
        if other_account != account_id
        for other in items
    )
