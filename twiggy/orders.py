"""Cart, preview, placement, tracking and cancellation.

The rule that matters most: an order exists only if a confirmation from `preview` is spent on it.
A confirmation belongs to one user, matches one exact cart, expires, and works once.
"""

import hashlib
import json

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import config
from .catalog import eta_minutes, get_dish
from .db import Cart, CartItem, Confirmation, Group, GroupGuest, Order, OrderItem, User, new_id, now, session
from .errors import TwiggyError
from .guardrails import normalise_allergens, normalise_diet, stricter_diet, untracked, violations

# (seconds after placing, stage). Compressed so a demo can watch a whole delivery in about five minutes.
LIFECYCLE = [
    (0, "PLACED"),
    (30, "ACCEPTED"),
    (75, "PREPARING"),
    (180, "OUT_FOR_DELIVERY"),
    (300, "DELIVERED"),
]
CANCELLABLE = {"PLACED", "ACCEPTED"}


# ---------------------------------------------------------------- cart


def get_cart(s: Session, user: User) -> Cart:
    cart = s.get(Cart, user.id)
    if cart is None:
        cart = Cart(user_id=user.id, restaurant_id=None, avoid_allergens=[], items=[])
        s.add(cart)
        s.flush()
    return cart


def total_of(cart: Cart) -> int:
    return sum(i.dish.price * i.quantity for i in cart.items)


def table_allergens(user: User, cart: Cart, extra_guest: GroupGuest | None = None) -> list[str]:
    """Everyone's allergens. In a group order the food shares a bag and a table, so one
    person's allergy applies to every dish."""
    guests = {i.guest_id: i.guest for i in cart.items if i.guest}
    if extra_guest:
        guests[extra_guest.id] = extra_guest
    return sorted({*user.allergens, *cart.avoid_allergens, *(a for g in guests.values() for a in g.allergens)})


def diet_for(user: User, cart: Cart, guest: GroupGuest | None) -> str:
    """Diet, unlike an allergy, is personal: each item follows the diet of whoever eats it."""
    return guest.diet if guest else stricter_diet(user.diet, cart.diet)


def cart_problems(user: User, cart: Cart) -> list[dict]:
    allergens = table_allergens(user, cart)
    return [
        {**v, "dish_id": i.dish_id}
        for i in cart.items
        for v in violations(i.dish, diet_for(user, cart, i.guest), allergens)
    ]


def cart_view(user: User, cart: Cart) -> dict:
    total = total_of(cart)
    slowest = max((i.dish.prep_minutes for i in cart.items), default=0)
    r = cart.restaurant
    return {
        "restaurant_id": r.id if r else None,
        "restaurant_name": r.name if r else None,
        "items": [
            {
                "dish_id": i.dish_id,
                "name": i.dish.name,
                "quantity": i.quantity,
                "unit_price": i.dish.price,
                "line_total": i.dish.price * i.quantity,
                "veg_type": i.dish.veg_type,
                "spice_level": i.dish.spice_level,
                "allergens": i.dish.allergens,
                "added_by": i.guest.name if i.guest else None,
            }
            for i in cart.items
        ],
        "total": total,
        "eta_minutes": eta_minutes(user, r, slowest) if r and cart.items else None,
        "budget": user.budget,
        "max_total": cart.max_total,
        "avoiding_allergens": table_allergens(user, cart),
        "diet": stricter_diet(user.diet, cart.diet),
        "problems": [p["message"] for p in cart_problems(user, cart)],
    }


def add_item(
    s: Session,
    user: User,
    dish_id: str,
    quantity: int = 1,
    *,
    avoid_allergens: list[str] | None = None,
    diet: str | None = None,
    max_total: int | None = None,
    replace_cart: bool = False,
    guest: GroupGuest | None = None,
) -> Cart:
    if not 1 <= quantity <= config.MAX_QUANTITY:
        raise TwiggyError("INVALID_QUANTITY", f"quantity must be between 1 and {config.MAX_QUANTITY}", 422)
    dish = get_dish(s, dish_id)
    r = dish.restaurant
    cart = get_cart(s, user)

    # Limits for this order are saved first, so they also judge the dish being added now.
    if avoid_allergens:
        cart.avoid_allergens = sorted({*cart.avoid_allergens, *normalise_allergens(avoid_allergens)})
    if diet:
        cart.diet = stricter_diet(normalise_diet(diet), cart.diet)
    if max_total is not None:
        cart.max_total = max_total

    found = violations(dish, diet_for(user, cart, guest), table_allergens(user, cart, guest))
    if found:
        raise TwiggyError(
            f"{found[0]['code']}_BLOCKED",
            "; ".join(v["message"] for v in found) + ". Not added.",
            422,
            dish_id=dish.id,
        )
    if r.city != user.city:
        raise TwiggyError("OUT_OF_DELIVERY_AREA", f"{r.name} is in {r.city}; your address is in {user.city}")
    if not r.is_open:
        raise TwiggyError("RESTAURANT_CLOSED", f"{r.name} is closed and cannot take orders")
    if cart.items and cart.restaurant_id != r.id:
        if not replace_cart:
            raise TwiggyError(
                "DIFFERENT_RESTAURANT",
                f"The cart has items from {cart.restaurant.name}. One order is from one restaurant. "
                "Ask the user, then repeat with replace_cart=true to start over.",
            )
        cart.items.clear()
        s.flush()

    cart.restaurant_id, cart.restaurant = r.id, r
    guest_id = guest.id if guest else None
    line = next((i for i in cart.items if i.dish_id == dish.id and i.guest_id == guest_id), None)
    if line is None:
        line = CartItem(user_id=user.id, dish_id=dish.id, dish=dish, quantity=0, guest_id=guest_id, guest=guest)
        cart.items.append(line)
    if line.quantity + quantity > config.MAX_QUANTITY:
        raise TwiggyError("INVALID_QUANTITY", f"At most {config.MAX_QUANTITY} of one dish per order", 422)
    line.quantity += quantity
    s.flush()
    return cart


def set_quantity(s: Session, user: User, dish_id: str, quantity: int, guest_id: str | None = None) -> Cart:
    """Change one line; 0 removes it."""
    if not 0 <= quantity <= config.MAX_QUANTITY:
        raise TwiggyError("INVALID_QUANTITY", f"quantity must be between 0 and {config.MAX_QUANTITY}", 422)
    cart = get_cart(s, user)
    line = next((i for i in cart.items if i.dish_id == dish_id.strip().upper() and i.guest_id == guest_id), None)
    if line is None:
        raise TwiggyError("NOT_IN_CART", f"{dish_id} is not in the cart", 404)
    if quantity:
        line.quantity = quantity
    else:
        cart.items.remove(line)
        if not cart.items:
            clear_cart(s, user)
    s.flush()
    return cart


def clear_cart(s: Session, user: User) -> Cart:
    cart = get_cart(s, user)
    cart.items.clear()
    cart.restaurant_id = cart.restaurant = cart.diet = cart.max_total = None
    cart.avoid_allergens = []
    # A shared link belongs to one cart; it must not outlive it.
    s.execute(update(Group).where(Group.host_id == user.id).values(closed=True))
    s.flush()
    return cart


# ---------------------------------------------------------------- preview and place


def _cart_hash(user: User, cart: Cart) -> str:
    """Fingerprint of everything the user agreed to: dishes, prices, people, address."""
    lines = sorted([i.dish_id, i.quantity, i.dish.price, i.guest_id or ""] for i in cart.items)
    content = json.dumps([user.id, user.address, cart.restaurant_id, lines])
    return hashlib.sha256(content.encode()).hexdigest()


def _check_orderable(user: User, cart: Cart) -> None:
    if not cart.items:
        raise TwiggyError("EMPTY_CART", "The cart is empty")
    if not cart.restaurant.is_open:
        raise TwiggyError("RESTAURANT_CLOSED", f"{cart.restaurant.name} has closed and cannot take orders")
    problems = cart_problems(user, cart)
    if problems:
        message = "; ".join(p["message"] for p in problems) + ". Remove it before ordering."
        raise TwiggyError("UNSAFE_CART", message, 422, problems=problems)


def _new_confirmation(s: Session, user: User, cart: Cart, needs_second_yes: bool) -> Confirmation:
    confirmation = Confirmation(
        id=new_id("cnf"),
        user_id=user.id,
        cart_hash=_cart_hash(user, cart),
        total=total_of(cart),
        needs_second_yes=needs_second_yes,
        expires_at=now() + config.CONFIRMATION_TTL_SECONDS,
    )
    s.add(confirmation)
    s.flush()
    return confirmation


def spending_limit(user: User, cart: Cart) -> tuple[int, str]:
    """The amount above which one yes is not enough, and whose limit it is."""
    limits = [(config.HIGH_VALUE_LIMIT, "Twiggy's double-check limit"), (user.budget, "your budget")]
    if cart.max_total is not None:
        limits.append((cart.max_total, "the limit you set for this order"))
    return min(limits, key=lambda x: x[0])


def preview(s: Session, user: User) -> dict:
    cart = get_cart(s, user)
    _check_orderable(user, cart)
    total = total_of(cart)
    limit, whose = spending_limit(user, cart)
    over = total > limit
    confirmation = _new_confirmation(s, user, cart, needs_second_yes=over)

    allergens = table_allergens(user, cart)
    warnings = []
    if over:
        warnings.append(f"₹{total:,} is above {whose} (₹{limit:,}), so it needs a second yes.")
    for a in untracked(allergens):
        warnings.append(f"Our menu data does not record {a.replace('_', ' ')}. Check with the restaurant.")
    checks = [
        {"check": "Allergens", "detail": _none_of(allergens)},
        {"check": "Diet", "detail": f"every dish fits a {stricter_diet(user.diet, cart.diet)} diet"},
        {"check": "Restaurant", "detail": f"{cart.restaurant.name} is open and delivers to {user.city}"},
        {"check": "Address", "detail": f"taken from the profile: {user.address}"},
    ]
    if any(i.guest for i in cart.items):
        checks[1]["detail"] = "every dish fits the diet of the person who added it"
    return {
        "confirmation_id": confirmation.id,
        "expires_in_seconds": config.CONFIRMATION_TTL_SECONDS,
        "cart": cart_view(user, cart),
        "total": total,
        "address": user.address,
        "safety_checks": checks,
        "warnings": warnings,
        "needs_second_yes": over,
        "next_step": "Show this to the user and wait for a clear yes before calling place_order.",
    }


def _none_of(allergens: list[str]) -> str:
    if not allergens:
        return "none to avoid"
    return "no dish is tagged with " + ", ".join(a.replace("_", " ") for a in allergens)


def place(user_id: str, confirmation_id: str) -> dict:
    """Place the previewed cart. Raises SECOND_CONFIRMATION_REQUIRED if one yes is not enough."""
    with session() as s:
        user = s.get(User, user_id)
        result = _spend_confirmation(s, user, confirmation_id)
        if isinstance(result, Order):
            return order_view(result)
        limit, whose = spending_limit(user, get_cart(s, user))
    # Raised after the transaction has committed: the first confirmation must stay spent and the
    # second one must exist. Raising inside the block would roll both back.
    raise TwiggyError(
        "SECOND_CONFIRMATION_REQUIRED",
        f"Not placed yet. The total of ₹{result.total:,} is above {whose} (₹{limit:,}). Ask the user again. "
        "Only if they say yes again, call place_order with the new confirmation_id.",
        confirmation_id=result.id,
        total=result.total,
    )


def _spend_confirmation(s: Session, user: User, confirmation_id: str) -> Order | Confirmation:
    c = s.get(Confirmation, confirmation_id.strip())
    # Someone else's id gets the same answer as a made-up one, so ids cannot be probed.
    if c is None or c.user_id != user.id:
        raise TwiggyError("INVALID_CONFIRMATION", "Unknown confirmation id. Call preview_order first.", 404)
    if c.used_at is not None:
        order_id = s.scalar(select(Order.id).where(Order.confirmation_id == c.id))
        message = f"This confirmation already placed order {order_id}." if order_id else "Already used."
        raise TwiggyError("CONFIRMATION_USED", message, order_id=order_id)
    if c.expires_at <= now():
        raise TwiggyError("CONFIRMATION_EXPIRED", "This preview has expired. Call preview_order again.", 410)
    cart = get_cart(s, user)
    _check_orderable(user, cart)
    if c.cart_hash != _cart_hash(user, cart):
        raise TwiggyError("CART_CHANGED", "The cart changed after this preview. Call preview_order again.")

    # Spend it in one atomic statement: of two simultaneous calls, only one can match used_at IS NULL.
    spent = s.execute(
        update(Confirmation).where(Confirmation.id == c.id, Confirmation.used_at.is_(None)).values(used_at=now())
    )
    if spent.rowcount != 1:
        raise TwiggyError("CONFIRMATION_USED", "This confirmation was just used.")

    if c.needs_second_yes:
        return _new_confirmation(s, user, cart, needs_second_yes=False)

    order = Order(
        id=new_id("ord"),
        user_id=user.id,
        restaurant_id=cart.restaurant_id,
        restaurant=cart.restaurant,
        confirmation_id=c.id,
        address=user.address,
        total=c.total,
        eta_minutes=eta_minutes(user, cart.restaurant, max(i.dish.prep_minutes for i in cart.items)),
        placed_at=now(),
        items=[
            OrderItem(
                dish_id=i.dish_id,
                name=i.dish.name,
                price=i.dish.price,
                quantity=i.quantity,
                guest_name=i.guest.name if i.guest else None,
            )
            for i in cart.items
        ],
    )
    s.add(order)
    clear_cart(s, user)
    return order


# ---------------------------------------------------------------- tracking (the simulator)


def status_of(order: Order, at: float | None = None) -> str:
    """The simulator. The stage is worked out from the clock, not advanced by a background job,
    so it survives restarts and a host that sleeps."""
    if order.cancelled_at is not None:
        return "CANCELLED"
    elapsed = ((at or now()) - order.placed_at) * config.SIMULATOR_SPEED
    return [stage for start, stage in LIFECYCLE if elapsed >= start][-1]


def order_view(order: Order) -> dict:
    status = status_of(order)
    stages = [
        {"status": stage, "at": order.placed_at + start / config.SIMULATOR_SPEED}
        for start, stage in LIFECYCLE
        if order.cancelled_at is None or order.placed_at + start / config.SIMULATOR_SPEED <= order.cancelled_at
    ]
    history = [x for x in stages if x["at"] <= now()]
    if order.cancelled_at is not None:
        history.append({"status": "CANCELLED", "at": order.cancelled_at})
    return {
        "order_id": order.id,
        "status": status,
        "restaurant_id": order.restaurant_id,
        "restaurant_name": order.restaurant.name,
        "items": [
            {
                "dish_id": i.dish_id,
                "name": i.name,
                "quantity": i.quantity,
                "unit_price": i.price,
                "added_by": i.guest_name,
            }
            for i in order.items
        ],
        "total": order.total,
        "address": order.address,
        "eta_minutes": order.eta_minutes,
        "placed_at": order.placed_at,
        "history": history,
        "can_cancel": status in CANCELLABLE,
    }


def recent_orders(s: Session, user: User, limit: int = 20) -> list[Order]:
    return list(s.scalars(select(Order).where(Order.user_id == user.id).order_by(Order.placed_at.desc()).limit(limit)))


def get_order(s: Session, user: User, order_id: str | None = None) -> Order:
    """One of the user's orders; the latest one if no id is given."""
    latest = None if order_id else next(iter(recent_orders(s, user, 1)), None)
    order = s.get(Order, order_id.strip()) if order_id else latest
    if order is None or order.user_id != user.id:
        raise TwiggyError("ORDER_NOT_FOUND", "No such order", 404)
    return order


def cancel(s: Session, user: User, order_id: str) -> Order:
    order = get_order(s, user, order_id)
    status = status_of(order)
    if status not in CANCELLABLE:
        raise TwiggyError("CANNOT_CANCEL", f"The order is {status}. It can be cancelled until PREPARING starts.")
    order.cancelled_at = now()
    s.flush()
    return order


# ---------------------------------------------------------------- memory


def usual(s: Session, user: User, restaurant: str = "") -> dict:
    """What the user orders most often, checked against today's profile and opening status."""
    counts: dict[str, list] = {}
    for order in recent_orders(s, user, 50):
        if order.cancelled_at is not None or restaurant.lower() not in order.restaurant.name.lower():
            continue
        for i in order.items:
            if i.guest_name is None:
                entry = counts.setdefault(i.dish_id, [0, i.name, order.restaurant, i.quantity])
                entry[0] += 1
    ranked = sorted(counts.items(), key=lambda kv: -kv[1][0])[:3]
    found = []
    for dish_id, (times, name, r, quantity) in ranked:
        dish = get_dish(s, dish_id)
        blocked = [v["message"] for v in violations(dish, user.diet, user.allergens)]
        found.append(
            {
                "dish_id": dish_id,
                "name": name,
                "restaurant_name": r.name,
                "times_ordered": times,
                "last_quantity": quantity,
                "price": dish.price,
                "available": r.is_open and r.city == user.city and not blocked,
                "blocked_because": blocked,
            }
        )
    return {"usual": found}
