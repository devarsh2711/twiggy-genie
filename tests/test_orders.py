"""The commerce rules, called directly."""

import threading

import pytest
from sqlalchemy import select

from twiggy import catalog, config, orders
from twiggy.db import Confirmation, Dish, Order, Restaurant, User, session
from twiggy.errors import TwiggyError


class fails_with:  # noqa: N801
    def __init__(self, code):
        self.code = code

    def __enter__(self):
        return self

    def __exit__(self, kind, error, _tb):
        assert kind is TwiggyError, f"expected {self.code}, got {error!r}"
        assert error.code == self.code
        self.error = error
        return True


def add(user, dish_id, quantity=1, **kwargs):
    with session() as s:
        u = s.get(User, user.id)
        return orders.cart_view(u, orders.add_item(s, u, dish_id, quantity, **kwargs))


def preview(user):
    with session() as s:
        return orders.preview(s, s.get(User, user.id))


def search(user, **filters):
    with session() as s:
        return catalog.search(s, s.get(User, user.id), **filters)


def set_open(restaurant_id, is_open):
    with session() as s:
        s.get(Restaurant, restaurant_id).is_open = is_open


# ---------------------------------------------------------------- search


def test_filters_hold_for_every_result(user):
    found = search(user, max_price=300, min_spice=3, max_eta_minutes=30, diet="veg", avoid_allergens=["nuts"], limit=20)
    dishes = [d for r in found["restaurants"] for d in r["dishes"]]
    assert dishes
    for d in dishes:
        assert d["price"] <= 300 and d["spice_level"] >= 3 and d["eta_minutes"] <= 30
        assert d["veg_type"] == "veg" and not {"peanut", "tree_nut"} & set(d["allergens"])
    assert all(r["is_open"] and r["city"] == "Bengaluru" for r in found["restaurants"])


def test_eta_is_preparation_plus_travel(user):
    with session() as s:
        dish, u = s.get(Dish, "D0001"), s.get(User, user.id)
        km = catalog.distance_km(u.lat, u.lng, dish.restaurant.lat, dish.restaurant.lng)
        eta = catalog.eta_minutes(u, dish.restaurant, dish.prep_minutes)
    assert 7 < km < 9  # R001 is about 8 km from the centre
    assert eta == pytest.approx(dish.prep_minutes + km / catalog.KMH * 60, abs=1)


def test_a_dish_word_does_not_match_a_restaurant_name(user):
    """Dosa Junction 7 only sells desserts."""
    for r in search(user, query="dosa", limit=20)["restaurants"]:
        assert all("Dosa" in d["name"] for d in r["dishes"])
    assert search(user, query="Dosa Junction 7")["restaurants"][0]["restaurant_id"] == "R007"


def test_unsafe_matches_are_explained(user):
    found = search(user, cuisine="Chinese", avoid_allergens=["soy"])
    assert not found["restaurants"]
    assert found["left_out_as_unsafe"]["reasons"]["contains soy"] > 0


# ---------------------------------------------------------------- cart


def test_cart_rules(user):
    add(user, "D0001")
    with session() as s:
        elsewhere = s.scalar(select(Dish.id).join(Restaurant).where(Restaurant.city == "Mumbai", Restaurant.is_open))
        neighbour = s.scalar(select(Dish.id).where(Dish.restaurant_id == "R007"))
    with fails_with("OUT_OF_DELIVERY_AREA"):
        add(user, elsewhere)
    with fails_with("DIFFERENT_RESTAURANT"):
        add(user, neighbour)
    with fails_with("INVALID_QUANTITY"):
        add(user, "D0001", 0)
    with fails_with("INVALID_QUANTITY"):
        add(user, "D0001", 50)  # 51 in total
    with fails_with("DISH_NOT_FOUND"):
        add(user, "D9999")
    assert add(user, neighbour, replace_cart=True)["restaurant_id"] == "R007"


def test_limits_said_for_this_order_cover_the_whole_cart(user):
    add(user, "D0003")  # Rava Upma: gluten, tree nut
    with session() as s:
        safe = s.scalar(select(Dish.id).where(Dish.restaurant_id == "R001", Dish.name.like("Idli%")))
    cart = add(user, safe, avoid_allergens=["cashews"])
    assert cart["problems"] == ["Rava Upma contains tree nut"]
    with fails_with("UNSAFE_CART"):
        preview(user)


# ---------------------------------------------------------------- preview and place


def test_happy_path(user):
    add(user, "D0001", 2)
    shown = preview(user)
    order = orders.place(user.id, shown["confirmation_id"])
    assert order["status"] == "PLACED" and order["total"] == shown["total"] == 686
    assert order["address"] == user.address
    with session() as s:
        assert orders.get_cart(s, s.get(User, user.id)).items == []


def test_a_restaurant_that_closes_after_the_preview(user):
    add(user, "D0001")
    shown = preview(user)
    set_open("R001", False)
    try:
        with fails_with("RESTAURANT_CLOSED"):
            orders.place(user.id, shown["confirmation_id"])
    finally:
        set_open("R001", True)


def test_a_profile_that_changes_after_the_preview(user):
    add(user, "D0003")
    shown = preview(user)
    with session() as s:
        s.get(User, user.id).allergens = ["tree_nut"]
    with fails_with("UNSAFE_CART"):
        orders.place(user.id, shown["confirmation_id"])


@pytest.mark.parametrize(("budget", "quantity"), [(100_000, 6), (300, 1)])  # above ₹2,000; above the budget
def test_expensive_orders_need_two_yeses(user, budget, quantity):
    with session() as s:
        s.get(User, user.id).budget = budget
    add(user, "D0001", quantity)
    shown = preview(user)
    assert shown["needs_second_yes"]
    with fails_with("SECOND_CONFIRMATION_REQUIRED") as refused:
        orders.place(user.id, shown["confirmation_id"])
    with fails_with("CONFIRMATION_USED"):  # repeating the first id does not count as the second yes
        orders.place(user.id, shown["confirmation_id"])
    assert orders.place(user.id, refused.error.details["confirmation_id"])["status"] == "PLACED"


def test_simultaneous_calls_place_one_order(user):
    add(user, "D0001")
    confirmation_id = preview(user)["confirmation_id"]
    results, start = [], threading.Barrier(8)

    def place():
        start.wait()
        try:
            results.append(orders.place(user.id, confirmation_id)["status"])
        except TwiggyError as e:
            results.append(e.code)

    threads = [threading.Thread(target=place) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("PLACED") == 1, results
    with session() as s:
        assert len(s.scalars(select(Order).where(Order.user_id == user.id)).all()) == 1


def test_confirmations_are_bound_to_expiry(user):
    add(user, "D0001")
    shown = preview(user)
    with session() as s:
        left = s.get(Confirmation, shown["confirmation_id"]).expires_at - orders.now()
    assert config.CONFIRMATION_TTL_SECONDS - 5 < left <= config.CONFIRMATION_TTL_SECONDS


# ---------------------------------------------------------------- after ordering


def test_lifecycle_and_cancellation(user):
    add(user, "D0001")
    order_id = orders.place(user.id, preview(user)["confirmation_id"])["order_id"]
    with session() as s:
        order = orders.get_order(s, s.get(User, user.id), order_id)
        seen = [orders.status_of(order, order.placed_at + t) for t in (0, 31, 76, 181, 301)]
        assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
        order.placed_at -= 100  # now PREPARING
    with session() as s, fails_with("CANNOT_CANCEL"):
        orders.cancel(s, s.get(User, user.id), order_id)
    with session() as s:
        order = orders.get_order(s, s.get(User, user.id), order_id)
        order.placed_at += 95
        assert orders.order_view(orders.cancel(s, s.get(User, user.id), order_id))["status"] == "CANCELLED"


def test_usual_is_checked_against_the_profile_of_today(user):
    for _ in range(2):
        add(user, "D0003")
        orders.place(user.id, preview(user)["confirmation_id"])
    with session() as s:
        u = s.get(User, user.id)
        assert orders.usual(s, u, "chaat")["usual"][0]["times_ordered"] == 2
        u.allergens = ["gluten"]
        assert orders.usual(s, u)["usual"][0]["available"] is False
