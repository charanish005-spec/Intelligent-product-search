"""Small text helpers shared by the catalog tools and the offline test model."""
from __future__ import annotations

import re

_WORD = re.compile(r"[a-z0-9]+")

# Words that mean the same thing for shopping purposes. Keys and values are
# normalized tokens (see norm()).
SYNONYMS: dict[str, set[str]] = {
    "pant": {"trouser", "jean"},
    "trouser": {"pant"},
    "sweater": {"pullover", "knit", "cardigan", "turtleneck", "crewneck"},
    "jumper": {"sweater", "pullover"},
    "pullover": {"sweater"},
    "shoe": {"footwear", "sneaker", "boot", "sandal", "flat", "loafer"},
    "trainer": {"sneaker"},
    "purse": {"bag", "clutch", "crossbody"},
    "handbag": {"bag", "crossbody", "tote"},
    "bag": {"tote", "clutch", "crossbody", "backpack"},
    "jewelry": {"jewelry", "earring", "necklace", "pendant", "hoop"},
    "jewellery": {"jewelry"},
    "earring": {"jewelry"},
    "necklace": {"jewelry", "pendant"},
    "coat": {"outerwear"},
    "jacket": {"outerwear"},
    "swimsuit": {"swimwear", "bikini"},
    "bikini": {"swimwear"},
    "pajama": {"sleepwear"},
    "pyjama": {"pajama", "sleepwear"},
    "hat": {"beanie", "cap"},
    "skirt": {"bottom"},
}


def norm(token: str) -> str:
    """Lowercase and crudely singularize ("dresses" -> "dress", "bags" -> "bag")."""
    t = token.lower()
    if len(t) > 4 and t.endswith("sses"):
        return t[:-2]
    if len(t) > 3 and t.endswith("es") and t[-3] in "sxz":
        return t[:-2]
    if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
        return t[:-1]
    return t


def tokens(text: str) -> list[str]:
    return [norm(w) for w in _WORD.findall(text.lower())]


def expand(term: str) -> set[str]:
    """A search term plus its synonyms, all normalized."""
    out: set[str] = set()
    for t in tokens(term):
        out.add(t)
        out |= SYNONYMS.get(t, set())
    return out
