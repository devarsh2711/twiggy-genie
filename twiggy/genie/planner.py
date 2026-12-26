"""Genie without a language model.

Free LLM tiers run out. When that happens (or no key is set) this rule-based planner takes over, using
the same MCP tools and the same policy, so the live link keeps working. It understands less than a
model does, and says so when it is lost.
"""

import re
from dataclasses import replace

from .policy import Limits, is_yes
from .turn import ToolFailed, Turn

DISH_WORDS = set(
    """aloo paratha bhel puri butter chicken chettinad kathi roll chilli paneer chocolate brownie chole bhature crab
    masala dabeli dal makhani egg biryani fried rice fish fry fruit custard grilled bowl gulab jamun hyderabadi idli
    sambar jeera kadai kung pao lemon dosa medu vada millet khichdi mutton mysore tikka salad pani pav bhaji peanut
    chikki prawn curry quinoa rasmalai rava upma rogan josh schezwan sprouts chaat dum hakka noodles manchurian
    thali""".split()  # noqa: SIM905
)
CUISINES = {
    "south indian": "South Indian", "north indian": "North Indian", "punjabi": "North Indian", "chinese": "Chinese",
    "street food": "Street Food", "snack": "Street Food", "snacks": "Street Food", "healthy": "Healthy",
    "dessert": "Desserts", "desserts": "Desserts", "sweet": "Desserts", "sweets": "Desserts", "meetha": "Desserts",
    "mithai": "Desserts", "seafood": "Seafood", "breakfast": "South Indian", "nashta": "South Indian",
}  # fmt: skip
MEALS = re.compile(r"\b(?:lunch|dinner|meal|food|khana|supper|brunch)\b", re.I)
SPELLING = {
    "biriyani": "biryani", "biriani": "biryani", "briyani": "biryani", "panner": "paneer", "chiken": "chicken",
    "noodle": "noodles", "omelette": "egg", "eggs": "egg", "idly": "idli", "murgh": "chicken", "chawal": "rice",
}  # fmt: skip
NUMBERS = {
    "a": 1, "an": 1, "one": 1, "ek": 1, "two": 2, "do": 2, "couple": 2, "three": 3, "teen": 3, "four": 4, "char": 4,
    "five": 5, "paanch": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "dozen": 12,
}  # fmt: skip
_NUMBER = r"(\d{1,3}|two|do|couple|three|teen|four|char|five|paanch|six|seven|eight|nine|ten|dozen|one|ek)"
ORDINALS = {
    "first": 0,
    "1st": 0,
    "pehla": 0,
    "second": 1,
    "2nd": 1,
    "doosra": 1,
    "third": 2,
    "3rd": 2,
    "last": -1,
}


def dish_query(text: str) -> str:
    words = [SPELLING.get(w, w) for w in re.findall(r"[a-z]+", text.lower())]
    singular = [w[:-1] if w.endswith("s") and w not in DISH_WORDS and w[:-1] in DISH_WORDS else w for w in words]
    return " ".join(w for w in singular if w in DISH_WORDS)


def cuisine_in(text: str) -> str:
    lowered = text.lower()
    return next((name for word, name in CUISINES.items() if re.search(rf"\b{word}\b", lowered)), "")


def restaurant_in(text: str) -> str:
    match = re.search(r"\b(?:from|at)\s+((?:the\s+)?[A-Z][\w']*(?:\s+(?:(?!I\b)[A-Z][\w']*|\d+))*)", text)
    return re.sub(r"^the\s+", "", match.group(1), flags=re.I) if match else ""


def has_signal(text: str) -> bool:
    """Is there anything here to search for?"""
    return bool(dish_query(text) or cuisine_in(text) or restaurant_in(text))


def quantity_in(text: str) -> int | None:
    match = re.search(rf"\bfor\s+{_NUMBER}\b", text, re.I) or re.search(rf"\b{_NUMBER}\b", text, re.I)
    if not match:
        return None
    word = match.group(1).lower()
    return min(int(word) if word.isdigit() else NUMBERS[word], 50) or None


def portions_in(text: str) -> int | None:
    """How many portions of a dish the message asks for. The 41 in "Dosa House 41" is not a quantity."""
    if not has_signal(text):
        return None
    name = restaurant_in(text)
    return quantity_in(text.replace(name, "") if name else text)


def _says(pattern: str, text: str) -> bool:
    return bool(re.search(rf"\b(?:{pattern})\b", text, re.I))


async def plan(turn: Turn, message: str, limits: Limits) -> None:
    text = re.sub(r"[?!.,]", " ", limits.rest)
    if turn.state.get("offers") and await _pick_offer(turn, text):
        return
    if _says(r"cancel", text):
        return await _cancel(turn)
    if _says(r"track|where(?:'s| is)|status|kahan", text):
        return await _track(turn)
    if _says(r"usual|regular|favou?rite|wahi", text):
        return await _usual(turn, text)
    if _says(r"(?:empty|clear) (?:the |my )?cart|start over", text):
        return await _empty(turn)
    if _cart_lines(turn) and await _edit_cart(turn, text, limits):
        return
    if _says(r"cart|check ?out|place (?:the |my )?order|order (?:it|this|now)", text) and not has_signal(text):
        return await _show_cart(turn)
    if has_signal(text) or limits.stated or MEALS.search(text) or turn.state.get("asked"):
        return await _find_and_add(turn, text, limits)
    if _says(r"hi|hello|hey|namaste|help|who are you|what can you do", text):
        return await turn.say(
            "Hi, I'm Genie. Tell me what you feel like, for example "
            '"something spicy under ₹300 in 30 minutes" or "chicken biryani for two".'
        )
    if is_yes(message):
        return await turn.say("There's nothing waiting for a yes. Tell me what you'd like to eat.")
    await turn.say(
        "I didn't catch a dish there. Try a dish or cuisine with any limits, like "
        '"paneer under ₹250" or "South Indian, not spicy".'
    )


def _cart_lines(turn: Turn) -> list[dict]:
    return [i for i in (turn.cart or {}).get("items", []) if i["added_by"] is None]


# ---------------------------------------------------------------- finding food


async def _find_and_add(turn: Turn, text: str, limits: Limits) -> None:
    query, cuisine, name = dish_query(text), cuisine_in(text), restaurant_in(text)
    quantity = portions_in(text) or 1
    if name:
        return await _from_restaurant(turn, name, query, quantity, limits)
    # "Under 300" is about the whole order, so for two portions each may cost 150.
    price = limits.max_total // quantity if limits.max_total else None
    filters = {
        "query": query,
        "cuisine": "" if query else cuisine,
        "max_price": price,
        "max_eta_minutes": limits.max_eta,
        "min_spice": limits.min_spice,
        "max_spice": limits.max_spice,
    }
    found = await turn.call("search_restaurants", **filters)
    if found["restaurants"]:
        return await _add_best(turn, found, quantity, limits)

    wanted = query or cuisine.lower() or "that"
    unsafe = found["left_out_as_unsafe"]
    if unsafe["count"]:
        reasons = " or ".join(sorted(unsafe["reasons"], key=lambda r: -unsafe["reasons"][r])[:2])
        why = f"Every match for {wanted} {reasons}, so I won't add it."
    elif price and (await turn.call("search_restaurants", query=query, cuisine=filters["cuisine"]))["restaurants"]:
        why = f"Nothing for {wanted} fits those limits."
    else:
        why = f"I couldn't find {wanted} at an open restaurant in {found['city']}."
    await _offer_instead(turn, why, query, filters, quantity)


async def _add(turn: Turn, dish: dict, restaurant: str, restaurant_id: str, quantity: int, limits: Limits) -> bool:
    """Add a dish, but never throw away a cart from another restaurant without asking."""
    other = bool(_cart_lines(turn)) and turn.cart["restaurant_id"] != restaurant_id
    if other and not _says(r"instead|rather|actually", limits.rest):
        turn.state["offers"] = [{"dish_id": dish["dish_id"], "name": dish["name"], "quantity": quantity}]
        await turn.say(
            f"The best match is **{dish['name']}** from {restaurant}, ₹{dish['price']}, but your cart is from "
            f"{turn.cart['restaurant_name']} and one order comes from one restaurant. Shall I replace your cart?"
        )
        return False
    await turn.call(
        "add_to_cart", dish_id=dish["dish_id"], quantity=quantity, max_total=limits.max_total, replace_cart=other
    )
    return True


async def _add_best(turn: Turn, found: dict, quantity: int, limits: Limits) -> None:
    # With a cart already open, a match from the same restaurant can simply join it.
    here = [r for r in found["restaurants"] if r["restaurant_id"] == turn.cart["restaurant_id"]]
    options = [(r, d) for r in here or found["restaurants"] for d in r["dishes"]]
    # Results come best-rated first; take the first one the budget covers, if there is one.
    r, dish = next((x for x in options if x[1]["price"] * quantity <= turn.cart["budget"]), options[0])
    if not await _add(turn, dish, r["name"], r["restaurant_id"], quantity, limits):
        return
    await turn.say(
        f"I picked **{dish['name']}** from {r['name']}: ₹{dish['price']}, rated {dish['rating']}, "
        f"spice {dish['spice_level']}/5, about {dish['eta_minutes']} minutes."
    )
    others = [d for _, d in options if d["name"].split(" (")[0] != dish["name"].split(" (")[0]]
    if others:
        await turn.say(f" {others[0]['name']} at ₹{others[0]['price']} would also fit.")


async def _offer_instead(turn: Turn, why: str, query: str, filters: dict, quantity: int) -> None:
    """The user asked for something specific we cannot give. Suggest close matches; do not choose for them."""
    attempts = [{**filters, "query": word, "cuisine": ""} for word in query.split() if word not in ("egg", "masala")]
    attempts += [{**filters, "query": "", "cuisine": ""}, {"max_price": filters["max_price"]}, {}]
    offers: list[dict] = []
    for attempt in attempts:
        for r in (await turn.call("search_restaurants", **attempt))["restaurants"]:
            for d in r["dishes"]:
                if len(offers) < 3 and d["name"].split(" (")[0] not in [o["name"].split(" (")[0] for o in offers]:
                    offers.append({**d, "restaurant_name": r["name"]})
        if len(offers) == 3:
            break
    turn.state["offers"] = [{"dish_id": o["dish_id"], "name": o["name"], "quantity": quantity} for o in offers]
    if not offers:
        return await _nearest_over_budget(turn, why, quantity)
    listing = "\n".join(
        f"{n}. **{o['name']}** from {o['restaurant_name']}, ₹{o['price']}, about {o['eta_minutes']} minutes"
        for n, o in enumerate(offers, 1)
    )
    await turn.say(f"{why} These are safe for you:\n\n{listing}\n\nWould you like one of these?")


async def _nearest_over_budget(turn: Turn, why: str, quantity: int) -> None:
    """Nothing safe fits the price at all. Say what the cheapest option costs and let the user decide."""
    turn.limits = replace(turn.limits, max_total=None, max_eta=None)
    found = await turn.call("search_restaurants", sort_by="price", limit=1)
    if not found["restaurants"]:
        return await turn.say(f"{why} I also couldn't find a safe alternative that is open now.")
    r = found["restaurants"][0]
    dish = r["dishes"][0]
    turn.state["offers"] = [{"dish_id": dish["dish_id"], "name": dish["name"], "quantity": quantity}]
    await turn.say(
        f"{why} In fact nothing safe for you costs that little here right now. The cheapest is **{dish['name']}** from "
        f"{r['name']} at ₹{dish['price']}. Would you like that?"
    )


async def _from_restaurant(turn: Turn, name: str, query: str, quantity: int, limits: Limits) -> None:
    found = await turn.call("search_restaurants", query=name, max_price=limits.max_total)
    if not found["restaurants"]:
        if found["closed_now"]:
            return await turn.say(f"{found['closed_now'][0]} is closed right now. Shall I look elsewhere?")
        similar = await turn.call("search_restaurants", query=name.split()[0], limit=3)
        names = [r["name"] for r in similar["restaurants"]]
        hint = f" Did you mean {' or '.join(names)}?" if names else " Which other restaurant or dish would you like?"
        return await turn.say(f"I can't find a restaurant called {name} in {found['city']}.{hint}")
    menu = await turn.call("get_menu", restaurant_id=found["restaurants"][0]["restaurant_id"])
    dishes = [d for d in menu["dishes"] if d["safe_for_user"]]
    wanted = [d for d in dishes if all(w in d["name"].lower() for w in query.split())]
    best = max(wanted or dishes, key=lambda d: d["rating"])
    await turn.call(
        "add_to_cart",
        dish_id=best["dish_id"],
        quantity=quantity,
        max_total=limits.max_total,
        replace_cart=bool(_cart_lines(turn)) and turn.cart["restaurant_id"] != menu["restaurant"]["restaurant_id"],
    )
    missing = f"They have no {query} that is safe for you. " if query and not wanted else ""
    await turn.say(
        f"{missing}The best-rated dish you can eat at {menu['restaurant']['name']} is **{best['name']}**, "
        f"₹{best['price']}, rated {best['rating']}."
    )


async def _pick_offer(turn: Turn, text: str) -> bool:
    offers = turn.state["offers"]
    lowered = text.lower()
    index = next((i for word, i in ORDINALS.items() if re.search(rf"\b{word}\b", lowered)), None)
    if index is None and (match := re.fullmatch(r"\s*(?:number|option|no|#)?\s*([1-3])\s*", lowered)):
        index = int(match.group(1)) - 1
    if index is None and _says(r"yes|ok|okay|sure|haan|that one|sounds good|go with (?:that|it)", lowered):
        index = 0
    if index is None:
        words = set(dish_query(text).split())
        scores = [len(words & set(o["name"].lower().split())) for o in offers]
        index = scores.index(max(scores)) if max(scores) else None
    if index is None or not -1 <= index < len(offers):
        return False
    offer = offers[index]
    replace = bool(_cart_lines(turn))
    await turn.call("add_to_cart", dish_id=offer["dish_id"], quantity=offer["quantity"], replace_cart=replace)
    await turn.say(f"Added {offer['quantity']} × **{offer['name']}**.")
    return True


# ---------------------------------------------------------------- changing the cart


def _line_named(turn: Turn, text: str) -> dict:
    """The cart line the user means: the one whose name overlaps most, else the last one touched."""
    lines = _cart_lines(turn)
    words = set(dish_query(text).split())
    best = max(lines, key=lambda i: len(words & set(i["name"].lower().split())))
    if words & set(best["name"].lower().split()):
        return best
    return next((i for i in lines if i["dish_id"] == turn.state.get("last_dish")), lines[-1])


async def _edit_cart(turn: Turn, text: str, limits: Limits) -> bool:
    swap = re.search(r"\b(?:swap|replace|change|exchange)\b(.*?)\b(?:for|with|to)\b(.*)", text, re.I)
    if swap:
        await _swap(turn, _line_named(turn, swap.group(1)), swap.group(2), limits)
        return True
    if limits.milder and not has_signal(text):
        await _swap(turn, _line_named(turn, ""), text, limits)
        return True
    if _says(r"cheaper|sasta", text):
        await _swap(turn, _line_named(turn, ""), "cheaper", limits)
        return True
    if _says(r"remove|delete|drop|hata(?:o| do)", text):
        line = _line_named(turn, text)
        await turn.call("update_cart", dish_id=line["dish_id"], quantity=0)
        await turn.say(f"Removed {line['name']}.")
        return True
    if _says(r"double", text):
        return await _set_quantity(turn, _line_named(turn, text), factor=2)
    more = re.search(rf"\b{_NUMBER}\s+(?:more|aur|extra)\b", text, re.I) or _says(r"another one|one more", text)
    if more:
        return await _set_quantity(turn, _line_named(turn, text), plus=quantity_in(text) or 1)
    make = re.search(rf"\b(?:make|set|change)\b.*?\b{_NUMBER}\b|\b{_NUMBER}\s+of\s+(?:them|those|it)\b", text, re.I)
    if make or re.fullmatch(rf"\s*{_NUMBER}\s*(?:please|pls)?\s*", text, re.I):
        return await _set_quantity(turn, _line_named(turn, text), to=quantity_in(text))
    if _says(r"add|also|plus|and|with|aur", text) and dish_query(text):
        await _add_from_same_restaurant(turn, text, limits)
        return True
    return False


async def _set_quantity(turn: Turn, line: dict, to: int = 0, plus: int = 0, factor: int = 1) -> bool:
    quantity = min(to or line["quantity"] * factor + plus, 50)
    await turn.call("update_cart", dish_id=line["dish_id"], quantity=quantity)
    await turn.say(f"That's now {quantity} × **{line['name']}**.")
    return True


async def _swap(turn: Turn, line: dict, wanted: str, limits: Limits) -> None:
    """Prefer the same restaurant, because one order comes from one kitchen."""
    menu = await turn.call("get_menu", restaurant_id=turn.cart["restaurant_id"])
    dishes = [d for d in menu["dishes"] if d["safe_for_user"] and d["dish_id"] != line["dish_id"]]
    dishes = [d for d in dishes if not set(d["allergens"]) & set(turn.cart["avoiding_allergens"])]
    base = line["name"].split(" (")[0]
    query = dish_query(wanted)
    if query:
        dishes = [d for d in dishes if all(w in d["name"].lower() for w in query.split())]
    if limits.max_spice is not None:
        dishes = [d for d in dishes if d["spice_level"] <= limits.max_spice]
    if limits.milder:
        dishes = [d for d in dishes if d["spice_level"] < line["spice_level"] and d["name"].split(" (")[0] != base]
    if "cheaper" in wanted:
        dishes = [d for d in dishes if d["price"] < line["unit_price"]]
    if not dishes:
        await turn.say(f"{menu['restaurant']['name']} has nothing safe like that, so I left your {line['name']} as is.")
        return
    limit = turn.cart["max_total"] or turn.cart["budget"]
    others = turn.cart["total"] - line["line_total"]
    affordable = [d for d in dishes if others + d["price"] * line["quantity"] <= limit]
    best = max(affordable or dishes, key=lambda d: d["rating"])
    await turn.call("add_to_cart", dish_id=best["dish_id"], quantity=line["quantity"])
    await turn.call("update_cart", dish_id=line["dish_id"], quantity=0)
    turn.state["last_dish"] = best["dish_id"]
    await turn.say(
        f"Swapped {line['name']} (spice {line['spice_level']}) for **{best['name']}** "
        f"(spice {best['spice_level']}, ₹{best['price']})."
    )


async def _add_from_same_restaurant(turn: Turn, text: str, limits: Limits) -> None:
    query = dish_query(text)
    menu = await turn.call("get_menu", restaurant_id=turn.cart["restaurant_id"])
    matches = [d for d in menu["dishes"] if all(w in d["name"].lower() for w in query.split())]
    safe = [d for d in matches if d["safe_for_user"]]
    if safe:
        best = max(safe, key=lambda d: d["rating"])
        await turn.call("add_to_cart", dish_id=best["dish_id"], quantity=quantity_in(text) or 1)
        return await turn.say(f"Added **{best['name']}**, ₹{best['price']}.")
    if matches:
        return await turn.say(f"I can't add that: {matches[0]['blocked_because'][0]}.")
    await turn.say(
        f"{menu['restaurant']['name']} doesn't serve {query}, and one order comes from one restaurant. "
        'Finish this order first, or say "empty the cart" to start again.'
    )


# ---------------------------------------------------------------- everything else


async def _show_cart(turn: Turn) -> None:
    if not turn.cart or not turn.cart["items"]:
        return await turn.say("Your cart is empty. What would you like to eat?")
    await turn.call("preview_order")


async def _empty(turn: Turn) -> None:
    for line in _cart_lines(turn):
        await turn.call("update_cart", dish_id=line["dish_id"], quantity=0)
    await turn.say("Your cart is empty now. What would you like instead?")


async def _track(turn: Turn) -> None:
    try:
        order = await turn.call("track_order")
    except ToolFailed:
        return await turn.say("You haven't placed an order yet.")
    status = order["status"].replace("_", " ").lower()
    await turn.say(f"Your order from {order['restaurant_name']} is **{status}**.")


async def _cancel(turn: Turn) -> None:
    try:
        order = await turn.call("track_order")
    except ToolFailed:
        return await turn.say("You have no placed order to cancel. Nothing in your cart has been ordered.")
    await turn.call("cancel_order", order_id=order["order_id"])
    await turn.say(f"Cancelled your ₹{order['total']:,} order from {order['restaurant_name']}.")


async def _usual(turn: Turn, text: str) -> None:
    usual = (await turn.call("get_usual", restaurant=restaurant_in(text)))["usual"]
    ready = next((u for u in usual if u["available"]), None)
    if ready:
        await turn.call("add_to_cart", dish_id=ready["dish_id"], quantity=ready["last_quantity"], replace_cart=True)
        times = f"{ready['times_ordered']} time{'s' if ready['times_ordered'] > 1 else ''}"
        return await turn.say(f"Your usual: **{ready['name']}** from {ready['restaurant_name']} (ordered {times}).")
    if usual:
        reason = usual[0]["blocked_because"] or [f"{usual[0]['restaurant_name']} is closed"]
        return await turn.say(f"Your usual is {usual[0]['name']}, but {reason[0]}. What would you like instead?")
    await turn.say("I don't know your usual yet, because you haven't ordered with me. What do you feel like today?")
