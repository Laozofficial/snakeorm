"""Small string helpers the ORM needs: snake_case, StudlyCase, plural and singular."""

from __future__ import annotations

import re

_IRREGULAR = {
    "person": "people", "man": "men", "woman": "women", "child": "children", "tooth": "teeth",
    "foot": "feet", "mouse": "mice", "goose": "geese", "ox": "oxen", "leaf": "leaves", "life": "lives",
    "knife": "knives", "wife": "wives", "half": "halves", "self": "selves", "elf": "elves",
}
_UNCOUNTABLE = {"sheep", "fish", "deer", "series", "species", "money", "rice", "information", "equipment", "news", "data", "media", "metadata"}
_SINGULAR_IRREGULAR = {plural: singular for singular, plural in _IRREGULAR.items()}


def snake(name: str) -> str:
    spaced = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", spaced).replace("-", "_").lower()


def studly(name: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[_\-\s]+", name) if part)


def camel(name: str) -> str:
    studlyName = studly(name)
    return studlyName[:1].lower() + studlyName[1:]


def plural(word: str) -> str:
    lowered = word.lower()
    if lowered in _UNCOUNTABLE:
        return word
    if lowered in _IRREGULAR:
        return _IRREGULAR[lowered]
    if re.search(r"[^aeiou]y$", lowered):
        return word[:-1] + "ies"
    if re.search(r"(s|x|z|ch|sh)$", lowered):
        return word + "es"
    if re.search(r"(f|fe)$", lowered) and lowered not in ("roof", "chef", "chief", "belief", "safe"):
        return re.sub(r"(f|fe)$", "ves", word)
    return word + "s"


def singular(word: str) -> str:
    lowered = word.lower()
    if lowered in _UNCOUNTABLE:
        return word
    if lowered in _SINGULAR_IRREGULAR:
        return _SINGULAR_IRREGULAR[lowered]
    if lowered.endswith("ies") and len(word) > 3:
        return word[:-3] + "y"
    if re.search(r"(ss|us|is)es$", lowered) or re.search(r"(x|z|ch|sh)es$", lowered):
        return word[:-2]
    if lowered.endswith("ves"):
        return word[:-3] + "f"
    if lowered.endswith("s") and not lowered.endswith("ss") and not lowered.endswith("us"):
        return word[:-1]
    return word
