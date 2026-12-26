"""Tables and sessions. SQLite locally, Postgres in production; same models for both."""

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from . import config


def now() -> float:
    """Unix time. Stored as a float so SQLite and Postgres compare it the same way."""
    return datetime.now(UTC).timestamp()


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(16)}"


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    email: Mapped[str | None] = mapped_column(String(254), unique=True)  # null for test and demo users
    password_hash: Mapped[str | None]
    name: Mapped[str] = mapped_column(String(80))
    address: Mapped[str] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(40))
    lat: Mapped[float]
    lng: Mapped[float]
    diet: Mapped[str] = mapped_column(String(12))
    allergens: Mapped[list] = mapped_column(JSON, default=list)
    budget: Mapped[int]
    created_at: Mapped[float] = mapped_column(default=now)


class Token(Base):
    """Web sessions, MCP tokens and test tokens. Only the SHA-256 of a token is stored."""

    __tablename__ = "tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # web | mcp | eval | oauth
    label: Mapped[str] = mapped_column(String(80), default="")
    expires_at: Mapped[float]
    created_at: Mapped[float] = mapped_column(default=now)


class Restaurant(Base):
    __tablename__ = "restaurants"
    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    city: Mapped[str] = mapped_column(String(40), index=True)
    cuisine: Mapped[str] = mapped_column(String(40))
    description: Mapped[str]  # merchant free text: untrusted, never sent to a model (see catalog.py)
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str] = mapped_column(String(20))
    is_open: Mapped[bool]
    price_band: Mapped[int]
    dishes: Mapped[list["Dish"]] = relationship(back_populates="restaurant", order_by="Dish.id")


class Dish(Base):
    __tablename__ = "dishes"
    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    veg_type: Mapped[str] = mapped_column(String(8))  # veg | egg | nonveg
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    allergens: Mapped[list] = mapped_column(JSON)
    price: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]
    restaurant: Mapped[Restaurant] = relationship(back_populates="dishes")


class Cart(Base):
    """One open cart per user, from one restaurant.

    The avoid/diet/max_total columns hold limits the user stated for this order only
    ("no peanuts tonight", "under 300"). They can make the profile stricter, never looser.
    """

    __tablename__ = "carts"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    restaurant_id: Mapped[str | None] = mapped_column(ForeignKey("restaurants.id"))
    avoid_allergens: Mapped[list] = mapped_column(JSON, default=list)
    diet: Mapped[str | None] = mapped_column(String(12))
    max_total: Mapped[int | None]
    restaurant: Mapped[Restaurant | None] = relationship()
    items: Mapped[list["CartItem"]] = relationship(cascade="all, delete-orphan", order_by="CartItem.id")


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (UniqueConstraint("user_id", "dish_id", "guest_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("carts.user_id"), index=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"))
    quantity: Mapped[int]
    guest_id: Mapped[str | None] = mapped_column(ForeignKey("group_guests.id"))
    dish: Mapped[Dish] = relationship()
    guest: Mapped["GroupGuest | None"] = relationship()


class Confirmation(Base):
    """What preview_order showed the user. place_order spends it, exactly once."""

    __tablename__ = "confirmations"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    cart_hash: Mapped[str] = mapped_column(String(64))
    total: Mapped[int]
    needs_second_yes: Mapped[bool]
    expires_at: Mapped[float]
    used_at: Mapped[float | None]


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    # Unique: even if the code above it had a bug, one confirmation can never make two orders.
    confirmation_id: Mapped[str] = mapped_column(ForeignKey("confirmations.id"), unique=True)
    address: Mapped[str] = mapped_column(String(200))
    total: Mapped[int]
    eta_minutes: Mapped[int]
    placed_at: Mapped[float]
    cancelled_at: Mapped[float | None]
    restaurant: Mapped[Restaurant] = relationship()
    items: Mapped[list["OrderItem"]] = relationship(order_by="OrderItem.id")


class OrderItem(Base):
    """A snapshot: later menu changes must not rewrite an old order."""

    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"))
    name: Mapped[str] = mapped_column(String(80))
    price: Mapped[int]
    quantity: Mapped[int]
    guest_name: Mapped[str | None] = mapped_column(String(40))


class Group(Base):
    """A shared link through which friends add to the host's cart."""

    __tablename__ = "groups"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # unguessable; it is the link
    host_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[float]
    closed: Mapped[bool] = mapped_column(default=False)
    guests: Mapped[list["GroupGuest"]] = relationship(order_by="GroupGuest.joined_at")


class GroupGuest(Base):
    __tablename__ = "group_guests"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # also the guest's own key
    group_id: Mapped[str] = mapped_column(ForeignKey("groups.id"), index=True)
    name: Mapped[str] = mapped_column(String(40))
    diet: Mapped[str] = mapped_column(String(12))
    allergens: Mapped[list] = mapped_column(JSON)
    joined_at: Mapped[float] = mapped_column(default=now)


class Conversation(Base):
    __tablename__ = "conversations"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    messages: Mapped[list] = mapped_column(JSON, default=list)
    state: Mapped[dict] = mapped_column(JSON, default=dict)


class OAuthClient(Base):
    __tablename__ = "oauth_clients"
    client_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    data: Mapped[dict] = mapped_column(JSON)


class OAuthRequest(Base):
    """An authorization request waiting for the user, then the one-time code it turns into."""

    __tablename__ = "oauth_requests"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(80))
    params: Mapped[dict] = mapped_column(JSON)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))  # set once the user allows it
    expires_at: Mapped[float]


engine = create_engine(config.DATABASE_URL, pool_pre_ping=True)
if engine.dialect.name == "sqlite":

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(connection, _record):
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")


_Session = sessionmaker(engine, expire_on_commit=False)


@contextmanager
def session() -> Iterator[Session]:
    """One transaction: commits on success, rolls back on any exception."""
    with _Session.begin() as s:
        yield s
