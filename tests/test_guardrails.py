import json
from types import SimpleNamespace

import pytest

from twiggy.config import ROOT
from twiggy.errors import TwiggyError
from twiggy.guardrails import normalise_allergens, normalise_diet, stricter_diet, untracked, violations


def dish(name="Test Dish", veg_type="veg", jain=True, allergens=()):
    return SimpleNamespace(name=name, veg_type=veg_type, jain_friendly=jain, allergens=list(allergens))


@pytest.mark.parametrize(
    ("words", "tags"),
    [
        (["Peanuts"], ["peanut"]),
        (["nuts"], ["peanut", "tree_nut"]),
        (["Milk", "eggs"], ["dairy", "egg"]),
        (["tree nuts"], ["tree_nut"]),
        (["prawns", "wheat"], ["gluten", "shellfish"]),
        (["peanut butter"], ["dairy", "peanut"]),
        (["sesame"], ["sesame"]),
        ([" "], []),
    ],
)
def test_everyday_words_become_dataset_tags(words, tags):
    assert normalise_allergens(words) == tags


def test_allergens_we_do_not_track_are_kept_and_checked_by_name():
    assert untracked(["sesame", "peanut"]) == ["sesame"]
    assert violations(dish("Fish Fry", "nonveg"), "nonveg", ["fish"])


@pytest.mark.parametrize(
    ("diet", "veg_type", "jain", "allowed"),
    [
        ("jain", "veg", True, True),
        ("jain", "veg", False, False),
        ("veg", "veg", False, True),
        ("veg", "egg", False, False),
        ("eggetarian", "egg", False, True),
        ("eggetarian", "nonveg", False, False),
        ("nonveg", "nonveg", False, True),
    ],
)
def test_diets(diet, veg_type, jain, allowed):
    assert (not violations(dish(veg_type=veg_type, jain=jain), diet, [])) is allowed


def test_a_diet_can_only_get_stricter():
    assert stricter_diet("veg", "nonveg") == "veg"
    assert stricter_diet("nonveg", "jain") == "jain"
    assert normalise_diet("Non-Vegetarian") == "nonveg"
    with pytest.raises(TwiggyError):
        normalise_diet("carnivore")


def test_dataset_tags_agree_with_dish_names():
    """The guardrails trust the tags, so check them against what the names say."""
    says = {
        "Peanut": "peanut",
        "Paneer": "dairy",
        "Butter": "dairy",
        "Egg ": "egg",
        "Prawn": "shellfish",
        "Crab": "shellfish",
    }
    for d in json.loads((ROOT / "data/dishes.json").read_text()):
        for word, allergen in says.items():
            assert word not in d["name"] or allergen in d["allergens"], d
