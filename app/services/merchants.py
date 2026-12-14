"""One shop, many spellings: «ТОВ "АТБ-МАРКЕТ"», «ATB» and «атб» are the same place."""

import re

# Looked for as whole words anywhere in the name. Extend as new spellings show up
_ALIASES = {
    "АТБ": r"атб|atb",
    "Сільпо": r"сільпо|сильпо|silpo",
    "Novus": r"novus|новус",
    "Ашан": r"ашан|auchan",
    "Фора": r"фора|fora",
    "Varus": r"varus|варус",
    "Lidl": r"lidl|лідл",
    "COOP Jednota": r"coop|jednota",
    "Tesco": r"tesco",
    "Billa": r"billa",
    "Kaufland": r"kaufland",
    "Biedronka": r"biedronka",
    "Żabka": r"[żz]abka",
    "WOG": r"wog",
    "OKKO": r"okko|окко",
    "SOCAR": r"socar",
    "Shell": r"shell",
    "Orlen": r"orlen",
    "Slovnaft": r"slovnaft",
    "McDonald's": r"mcdonald'?s?|макдональдз?",
    "KFC": r"kfc",
    "Rozetka": r"rozetka|розетка",
    "Нова пошта": r"нова пошта|новапошта|nova ?po(?:sh)?ta|nova ?post",
    "Netflix": r"netflix",
    "Spotify": r"spotify",
    "Uber": r"uber",
    "Bolt": r"bolt",
}
_KNOWN = [
    (name, re.compile(rf"(?<!\w)(?:{pattern})(?!\w)", re.IGNORECASE))
    for name, pattern in _ALIASES.items()
]
_LEGAL_FORM = re.compile(
    r"(?<!\w)(?:тов|фоп|пп|прат|пат|ат|llc|ltd|s\.\s?r\.\s?o\.|a\.\s?s\.|sp\.\s?z\s?o\.\s?o\.)(?!\w)",
    re.IGNORECASE,
)


def normalize_merchant(name: str) -> str:
    """The shop's usual name if it is known, otherwise the name without legal noise."""
    for usual, pattern in _KNOWN:
        if pattern.search(name):
            return usual
    cleaned = _LEGAL_FORM.sub(" ", name)
    cleaned = " ".join(cleaned.translate(str.maketrans("", "", '"«»“”„')).split()).strip(" ,.-")
    return cleaned or " ".join(name.split())
