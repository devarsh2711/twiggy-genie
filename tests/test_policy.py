import pytest

from twiggy.genie.policy import is_no, is_yes, question_for, read_limits


@pytest.mark.parametrize(
    "text", ["yes", "Yes!", "ok, order it", "yes, place the order", "haan kar do", "go ahead please"]
)
def test_yes(text):
    assert is_yes(text)


@pytest.mark.parametrize(
    "text",
    [
        "yes but make it two",
        "yes, add a dosa",
        "is it spicy?",
        "ok what about dessert",
        "no",
        "yes no",
        "",
        "order biryani",
    ],
)
def test_not_a_yes(text):
    assert not is_yes(text)


def test_no():
    assert is_no("no thanks") and is_no("cancel it") and not is_no("no peanuts")


def test_limits_from_the_brief():
    found = read_limits("order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian")
    assert (found.max_total, found.max_eta, found.min_spice) == (300, 30, 3)
    assert found.avoid == ["peanut"] and found.diet == "veg"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("within 30 minutes", {"max_eta": 30, "max_total": None}),
        ("kuch teekha 250 ke andar, moongfali mat dalna", {"max_total": 250, "min_spice": 3, "avoid": ["peanut"]}),
        ("no nuts, milk or eggs", {"avoid": ["dairy", "egg", "peanut", "tree_nut"]}),
        ("dinner without dairy", {"avoid": ["dairy"]}),
        ("vegan lunch", {"diet": "veg", "avoid": ["dairy", "egg"]}),
        ("non-veg biryani", {"diet": None}),
        ("I'm not vegetarian", {"diet": None}),
        ("something not too spicy", {"max_spice": 1, "min_spice": None}),
        ("swap it for something less spicy", {"max_spice": None, "min_spice": None, "milder": True}),
        ("dinner for 100 people under 5000", {"max_total": 5000}),
    ],
)
def test_limits(text, expected):
    found = read_limits(text)
    assert {k: getattr(found, k) for k in expected} == expected


def ask(text, signal=False, context=False, just_asked=False):
    return question_for(text, read_limits(text), signal, context, just_asked)


def test_asks_only_when_there_is_nothing_to_go_on():
    assert ask("something nice")
    assert ask("make it two")
    assert not ask("make it two", context=True)
    assert not ask("something spicy")
    assert not ask("order dosa", signal=True)
    assert not ask("where is my order")
    assert not ask("anything", just_asked=True)  # never two questions in a row
