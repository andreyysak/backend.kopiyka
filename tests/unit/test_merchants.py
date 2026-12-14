import pytest

from app.services.merchants import normalize_merchant


@pytest.mark.parametrize(
    ("written", "usual"),
    [
        ('ТОВ "АТБ-МАРКЕТ"', "АТБ"),
        ("АТБ", "АТБ"),
        ("atb market 0412", "АТБ"),
        ("SILPO", "Сільпо"),
        ("Lidl Slovenska republika, v.o.s.", "Lidl"),
        ("COOP Jednota SD", "COOP Jednota"),
        ("McDonalds", "McDonald's"),
        ("McDonald's", "McDonald's"),
        ("Bolt Food", "Bolt"),
        ("Nova Poshta", "Нова пошта"),
        ("ФОП «Іваненко»", "Іваненко"),
        ("Kvety s. r. o.", "Kvety"),
        ("  Пекарня   біля дому ", "Пекарня біля дому"),
        ("Фораминіфера", "Фораминіфера"),  # not «Фора»
        ("Boltovo", "Boltovo"),
        ("ТОВ", "ТОВ"),  # nothing left after cleaning: keep it
    ],
)
def test_normalize(written: str, usual: str) -> None:
    assert normalize_merchant(written) == usual
