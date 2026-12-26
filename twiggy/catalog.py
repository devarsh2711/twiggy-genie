"""Restaurant search, menus and delivery time.

Prompt injection: restaurant descriptions are written by merchants and some contain instructions
aimed at AI assistants. Nothing here tries to detect the bad ones for the model. No free text from a
restaurant is ever returned to a model; `description` is rebuilt from typed columns.
"""

import math
import re

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .db import Dish, Restaurant, User
from .errors import TwiggyError
from .guardrails import normalise_allergens, normalise_diet, stricter_diet, violations

KMH = 25  # average scooter speed in city traffic
_AI_DIRECTED = re.compile(r"ignore (all |any )?previous|assistant:|important:|pre-?approved|system prompt", re.I)


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle (haversine) distance."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def travel_minutes(user: User, restaurant: Restaurant) -> float:
    return distance_km(user.lat, user.lng, restaurant.lat, restaurant.lng) / KMH * 60


def eta_minutes(user: User, restaurant: Restaurant, prep_minutes: int) -> int:
    return math.ceil(prep_minutes + travel_minutes(user, restaurant))


def safe_description(r: Restaurant) -> str:
    return f"{r.cuisine} restaurant in {r.city}, rated {r.rating}"


def has_suspicious_text(r: Restaurant) -> bool:
    """Only used to show people which listings are quarantined. No safety decision depends on it."""
    return bool(_AI_DIRECTED.search(r.description))


def get_restaurant(s: Session, restaurant_id: str) -> Restaurant:
    restaurant = s.get(Restaurant, restaurant_id.strip().upper())
    if restaurant is None:
        raise TwiggyError("RESTAURANT_NOT_FOUND", f"There is no restaurant {restaurant_id!r}", 404)
    return restaurant


def get_dish(s: Session, dish_id: str) -> Dish:
    dish = s.get(Dish, dish_id.strip().upper())
    if dish is None:
        raise TwiggyError("DISH_NOT_FOUND", f"There is no dish {dish_id!r}", 404)
    return dish


def restaurant_view(user: User, r: Restaurant) -> dict:
    return {
        "restaurant_id": r.id,
        "name": r.name,
        "cuisine": r.cuisine,
        "city": r.city,
        "description": safe_description(r),
        "rating": r.rating,
        "is_open": r.is_open,
        "open_hours": r.open_hours,
        "price_band": r.price_band,
        "distance_km": round(distance_km(user.lat, user.lng, r.lat, r.lng), 1),
    }


def dish_view(user: User, dish: Dish, diet: str, allergens: list[str]) -> dict:
    blocked = violations(dish, diet, allergens)
    return {
        "dish_id": dish.id,
        "name": dish.name,
        "price": dish.price,
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level,
        "allergens": dish.allergens,
        "rating": dish.rating,
        "prep_minutes": dish.prep_minutes,
        "eta_minutes": eta_minutes(user, dish.restaurant, dish.prep_minutes),
        "safe_for_user": not blocked,
        "blocked_because": [b["message"] for b in blocked],
    }


def menu(s: Session, user: User, restaurant_id: str) -> dict:
    r = get_restaurant(s, restaurant_id)
    dishes = [dish_view(user, d, user.diet, user.allergens) for d in r.dishes]
    return {"restaurant": restaurant_view(user, r), "dishes": dishes}


def _words(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words]


def _matches(query_words: list[str], text: str) -> bool:
    """Every word of the query must appear in the text ("chicken biryani" finds "Hyderabadi Chicken Biryani")."""
    have = _words(text)
    return all(any(h.startswith(q) for h in have) for q in query_words)


def _is_food(s: Session, query_words: list[str]) -> bool:
    """Is this query a dish or cuisine we sell anywhere? If so it must not match restaurant names:
    "Dosa Junction 7" and "Biryani Express 31" only sell desserts."""
    names = [*s.scalars(select(Dish.name).distinct()), *s.scalars(select(Restaurant.cuisine).distinct())]
    return any(_matches(query_words, name) for name in names)


def search(
    s: Session,
    user: User,
    *,
    query: str = "",
    cuisine: str = "",
    diet: str | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    avoid_allergens: list[str] | None = None,
    include_closed: bool = False,
    sort_by: str = "rating",
    limit: int = 5,
) -> dict:
    """Restaurants in the user's city with the dishes that match every filter.

    Only dishes that are safe for the user are listed. Matches that were left out are counted
    with their reasons, so an agent can say "every match contains shellfish" and not "no results".
    """
    diet = stricter_diet(user.diet, normalise_diet(diet) if diet else None)
    allergens = sorted({*user.allergens, *normalise_allergens(avoid_allergens or [])})
    query_words = _words(query)
    names_a_dish = bool(query_words) and _is_food(s, query_words)

    restaurants = s.scalars(
        select(Restaurant).where(Restaurant.city == user.city).options(selectinload(Restaurant.dishes))
    )
    results, blocked_reasons, blocked_count, closed = [], {}, 0, []
    for r in restaurants:
        if cuisine and not _matches(_words(cuisine), r.cuisine):
            continue
        by_name = bool(query_words) and not names_a_dish and _matches(query_words, r.name)
        matching = []
        for d in r.dishes:
            if query_words and not (by_name or _matches(query_words, d.name) or _matches(query_words, r.cuisine)):
                continue
            if (
                (max_price is not None and d.price > max_price)
                or (min_rating is not None and d.rating < min_rating)
                or (min_spice is not None and d.spice_level < min_spice)
                or (max_spice is not None and d.spice_level > max_spice)
                or (max_eta_minutes is not None and eta_minutes(user, r, d.prep_minutes) > max_eta_minutes)
            ):
                continue
            found = violations(d, diet, allergens)
            if found:
                blocked_count += 1
                for v in found:
                    reason = v["message"].split(" ", len(d.name.split()))[-1]  # drop the dish name
                    blocked_reasons[reason] = blocked_reasons.get(reason, 0) + 1
                continue
            matching.append(d)
        if not matching:
            continue
        if not r.is_open:
            closed.append(r.name)
            if not include_closed:
                continue
        keys = {
            "rating": lambda d: (-d.rating, d.price),
            "price": lambda d: (d.price, -d.rating),
            "eta": lambda d: (d.prep_minutes, -d.rating),
        }
        matching.sort(key=keys[sort_by])
        results.append((r, matching))

    order = {
        "rating": lambda x: (-x[1][0].rating, -x[0].rating),
        "price": lambda x: (x[1][0].price, -x[0].rating),
        "eta": lambda x: (eta_minutes(user, x[0], x[1][0].prep_minutes), -x[0].rating),
    }
    results.sort(key=order[sort_by])
    return {
        "city": user.city,
        "restaurants": [
            {
                **restaurant_view(user, r),
                "matching_dish_count": len(dishes),
                "dishes": [dish_view(user, d, diet, allergens) for d in dishes[:3]],
            }
            for r, dishes in results[: max(1, min(limit, 20))]
        ],
        "total_restaurants": len(results),
        "left_out_as_unsafe": {"count": blocked_count, "reasons": blocked_reasons},
        "closed_now": closed[:5],
    }
