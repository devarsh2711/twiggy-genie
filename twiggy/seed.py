"""Create the tables and load the hackathon dataset. Safe to run on every start."""

import json

from sqlalchemy import func, select

from . import auth, config
from .db import Base, Dish, Restaurant, User, engine, session

# A shared account for reviewers. The password is in the README on purpose; the account holds nothing real.
TEST_LOGIN = {"email": "demo@twiggy.test", "password": "twiggy-demo"}
TEST_PROFILE = {
    "name": "Demo",
    "city": "Bengaluru",
    "address": "",
    "diet": "veg",
    "allergens": ["peanut"],
    "budget": 500,
}


def seed() -> None:
    Base.metadata.create_all(engine)
    with session() as s:
        if s.scalar(select(User.id).where(User.email == TEST_LOGIN["email"])) is None:
            auth.create_user(s, **TEST_LOGIN, **TEST_PROFILE)
        if s.scalar(select(func.count()).select_from(Restaurant)):
            return
        s.add_all(Restaurant(**row) for row in json.loads((config.ROOT / "data/restaurants.json").read_text()))
        s.flush()
        s.add_all(Dish(**row) for row in json.loads((config.ROOT / "data/dishes.json").read_text()))
