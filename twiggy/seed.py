"""Create the tables and load the hackathon dataset. Safe to run on every start."""

import json

from sqlalchemy import func, select

from . import config
from .db import Base, Dish, Restaurant, engine, session


def seed() -> None:
    Base.metadata.create_all(engine)
    with session() as s:
        if s.scalar(select(func.count()).select_from(Restaurant)):
            return
        s.add_all(Restaurant(**row) for row in json.loads((config.ROOT / "data/restaurants.json").read_text()))
        s.flush()
        s.add_all(Dish(**row) for row in json.loads((config.ROOT / "data/dishes.json").read_text()))
