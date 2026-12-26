"""Group orders: friends open a link, say what they cannot eat, and add dishes to the host's cart.

Guests need no account. They can add and remove their own dishes; only the host can order.
"""

from sqlalchemy import update
from sqlalchemy.orm import Session

from . import orders
from .catalog import dish_view, restaurant_view
from .db import Group, GroupGuest, User, new_id, now
from .errors import TwiggyError
from .guardrails import normalise_allergens, normalise_diet

GROUP_TTL = 3 * 3600
MAX_GUESTS = 20


def open_group(s: Session, host: User) -> Group:
    cart = orders.get_cart(s, host)
    if not cart.items:
        raise TwiggyError("EMPTY_CART", "Add a first dish, so your friends know which restaurant it is")
    s.execute(update(Group).where(Group.host_id == host.id).values(closed=True))
    group = Group(id=new_id("grp"), host_id=host.id, expires_at=now() + GROUP_TTL, guests=[])
    s.add(group)
    s.flush()
    return group


def find_group(s: Session, group_id: str) -> tuple[Group, User]:
    group = s.get(Group, group_id)
    if group is None or group.closed or group.expires_at < now():
        raise TwiggyError("GROUP_CLOSED", "This group order is closed or the link is wrong", 404)
    return group, s.get(User, group.host_id)


def join(s: Session, group_id: str, name: str, diet: str, allergens: list[str]) -> GroupGuest:
    group, _ = find_group(s, group_id)
    if len(group.guests) >= MAX_GUESTS:
        raise TwiggyError("GROUP_FULL", f"A group order can have {MAX_GUESTS} guests")
    guest = GroupGuest(
        id=new_id("gst"),
        group_id=group.id,
        name=name.strip()[:40] or "Guest",
        diet=normalise_diet(diet),
        allergens=normalise_allergens(allergens),
    )
    s.add(guest)
    s.flush()
    return guest


def _guest(s: Session, group: Group, guest_id: str) -> GroupGuest:
    guest = s.get(GroupGuest, guest_id)
    if guest is None or guest.group_id != group.id:
        raise TwiggyError("NOT_IN_GROUP", "Join this group order first", 403)
    return guest


def view(s: Session, group_id: str, guest_id: str | None = None) -> dict:
    group, host = find_group(s, group_id)
    cart = orders.get_cart(s, host)
    result = {
        "host_name": host.name,
        "restaurant": restaurant_view(host, cart.restaurant),
        "guests": [g.name for g in group.guests],
        "cart": orders.cart_view(host, cart),
    }
    if guest_id:
        guest = _guest(s, group, guest_id)
        allergens = orders.table_allergens(host, cart, guest)
        result["me"] = {"name": guest.name, "diet": guest.diet}
        result["my_items"] = {i.dish_id: i.quantity for i in cart.items if i.guest_id == guest.id}
        result["menu"] = [dish_view(host, d, guest.diet, allergens) for d in cart.restaurant.dishes]
    return result


def set_guest_item(s: Session, group_id: str, guest_id: str, dish_id: str, quantity: int) -> dict:
    group, host = find_group(s, group_id)
    guest = _guest(s, group, guest_id)
    cart = orders.get_cart(s, host)
    if not any(d.id == dish_id for d in cart.restaurant.dishes):
        raise TwiggyError("DIFFERENT_RESTAURANT", f"This order is from {cart.restaurant.name}")
    mine = next((i for i in cart.items if i.dish_id == dish_id and i.guest_id == guest.id), None)
    if mine:
        orders.set_quantity(s, host, dish_id, quantity, guest.id)
    elif quantity:
        orders.add_item(s, host, dish_id, quantity, guest=guest)
    return view(s, group_id, guest_id)
