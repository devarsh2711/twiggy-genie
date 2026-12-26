"""The food-safety rules. Pure functions: no database, no network, no model.

Every path that touches a cart (REST, MCP, Genie, group links) calls `violations`, and it is
called again at preview and again at placement.
"""

import re
from collections.abc import Iterable

from .errors import TwiggyError

# Diets from strictest to loosest, with the dishes each one accepts.
DIETS = ("jain", "veg", "eggetarian", "nonveg")
_VEG_TYPES = {"veg": {"veg"}, "eggetarian": {"veg", "egg"}, "nonveg": {"veg", "egg", "nonveg"}}

ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")
_ALIASES = {
    "dairy": "milk lactose butter ghee cheese curd paneer cream doodh",
    "gluten": "wheat maida atta",
    "soy": "soya soybean",
    "peanut": "groundnut moongfali mungfali",
    "tree_nut": "treenut almond cashew walnut pistachio kaju badam pista",
    "egg": "anda",
    "shellfish": "prawn shrimp crab lobster crustacean",
}
_LOOKUP = {word: allergen for allergen, words in _ALIASES.items() for word in (allergen, *words.split())}
_GROUPS = {"nut": {"peanut", "tree_nut"}, "seafood": {"shellfish", "fish"}}

_DIET_ALIASES = {
    "vegetarian": "veg",
    "non_veg": "nonveg",
    "non_vegetarian": "nonveg",
    "nonvegetarian": "nonveg",
    "egg": "eggetarian",
    "eggitarian": "eggetarian",
}


def _slug(text: str) -> str:
    return re.sub(r"[\s-]+", "_", str(text).strip().lower())


def normalise_diet(diet: str) -> str:
    value = _slug(diet)
    value = _DIET_ALIASES.get(value, value)
    if value not in DIETS:
        raise TwiggyError("INVALID_DIET", f"diet must be one of {', '.join(DIETS)}", 422)
    return value


def _known(word: str) -> set[str]:
    for candidate in (word, word.removesuffix("s"), word.removesuffix("es")):
        if candidate in _GROUPS:
            return _GROUPS[candidate]
        if candidate in _LOOKUP:
            return {_LOOKUP[candidate]}
    return set()


def normalise_allergens(names: Iterable[str]) -> list[str]:
    """Map everyday words to the dataset's tags: "nuts" becomes peanut and tree_nut.

    A word we do not know is kept, not dropped: see `untracked`.
    """
    found: set[str] = set()
    for name in names:
        phrase = _slug(name)
        # "peanut butter" is unknown as a phrase, so its words are tried too. Over-matching is the safe side.
        known = _known(phrase) or {tag for word in phrase.split("_") for tag in _known(word)}
        if phrase:
            found |= known or {phrase[:40]}
    return sorted(found)


def untracked(allergens: Iterable[str]) -> list[str]:
    """Allergens the menu data has no tag for (sesame, mustard...). We can only warn about these."""
    return [a for a in allergens if a not in ALLERGENS]


def stricter_diet(a: str, b: str | None) -> str:
    return a if b is None else min(a, b, key=DIETS.index)


def diet_allows(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    if diet == "jain":
        return veg_type == "veg" and jain_friendly
    return veg_type in _VEG_TYPES[diet]


def violations(dish, diet: str, allergens: Iterable[str]) -> list[dict[str, str]]:
    """Why this dish must not be served to someone with this diet and these allergens."""
    found = []
    for allergen in allergens:
        # Untracked allergens have no tag, so the best available check is the dish name ("Fish Fry").
        if allergen in dish.allergens or (allergen not in ALLERGENS and allergen in _slug(dish.name)):
            found.append({"code": "ALLERGEN", "message": f"{dish.name} contains {allergen.replace('_', ' ')}"})
    if not diet_allows(diet, dish.veg_type, dish.jain_friendly):
        kind = {"egg": "contains egg", "nonveg": "is non-vegetarian"}.get(dish.veg_type, "is not Jain-friendly")
        found.append({"code": "DIET", "message": f"{dish.name} {kind}, which breaks a {diet} diet"})
    return found
