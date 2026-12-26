"""Accounts, profiles and bearer tokens."""

import hashlib
import re
import secrets
import time
from collections import defaultdict, deque

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .db import Token, User, new_id, now
from .errors import TwiggyError
from .guardrails import normalise_allergens, normalise_diet

CITIES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
_CITY_ALIASES = {"bangalore": "Bengaluru", "new delhi": "Delhi", "bombay": "Mumbai", "madras": "Chennai"}
DAY = 86400
# "genie" tokens are made for one chat turn and revoked after it.
TOKEN_DAYS = {"web": 14, "mcp": 90, "eval": 60, "oauth": 30, "genie": 0.01}

# OWASP's argon2id minimum (19 MiB, 2 passes): the free host has 512 MB of memory.
_hasher = PasswordHasher(memory_cost=19456, time_cost=2, parallelism=1)
_DUMMY_HASH = _hasher.hash("no such user")


def normalise_city(city: str) -> str:
    key = city.strip().lower()
    for name in CITIES:
        if name.lower() == key:
            return name
    if key in _CITY_ALIASES:
        return _CITY_ALIASES[key]
    raise TwiggyError("UNKNOWN_CITY", f"Twiggy delivers in {', '.join(CITIES)}", 422)


def set_profile(
    user: User, *, name: str, city: str, address: str, diet: str, allergens: list[str], budget: int
) -> None:
    if not 1 <= budget <= 100_000:
        raise TwiggyError("INVALID_BUDGET", "budget must be between 1 and 100000 rupees", 422)
    user.name = name.strip()[:80] or "Guest"
    user.city = normalise_city(city)
    # Distances are measured from the city centre; there is no geocoder for the street address.
    user.lat, user.lng = CITIES[user.city]
    user.address = address.strip()[:200] or f"City Centre, {user.city}"
    user.diet = normalise_diet(diet)
    user.allergens = normalise_allergens(allergens)
    user.budget = budget


def create_user(s: Session, email: str | None = None, password: str | None = None, **profile) -> User:
    user = User(id=new_id("usr"), email=None, password_hash=None)
    if email is not None:
        user.email = _clean_email(email)
        if len(password or "") < 8:
            raise TwiggyError("WEAK_PASSWORD", "Use a password of at least 8 characters", 422)
        if s.scalar(select(User.id).where(User.email == user.email)):
            raise TwiggyError("EMAIL_TAKEN", "An account with this email already exists")
        user.password_hash = _hasher.hash(password)
    set_profile(user, **profile)
    s.add(user)
    s.flush()
    return user


def check_password(s: Session, email: str, password: str) -> User:
    user = s.scalar(select(User).where(User.email == _clean_email(email)))
    try:
        # Unknown emails are checked against a dummy hash, so both cases take the same time.
        _hasher.verify(user.password_hash if user else _DUMMY_HASH, password)
    except VerificationError:
        user = None
    if user is None:
        raise TwiggyError("BAD_LOGIN", "Wrong email or password", 401)
    return user


def _clean_email(email: str) -> str:
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]{1,64}@[^@\s]+\.[^@\s]+", email) or len(email) > 254:
        raise TwiggyError("INVALID_EMAIL", "That does not look like an email address", 422)
    return email


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(s: Session, user_id: str, kind: str, label: str = "") -> str:
    token = f"twg_{secrets.token_urlsafe(32)}"
    s.add(
        Token(
            token_hash=_digest(token),
            user_id=user_id,
            kind=kind,
            label=label[:80],
            expires_at=now() + TOKEN_DAYS[kind] * DAY,
        )
    )
    return token


def find_token(s: Session, token: str) -> Token | None:
    row = s.get(Token, _digest(token))
    return row if row and row.expires_at > now() else None


def revoke_token(s: Session, token: str) -> None:
    s.execute(delete(Token).where(Token.token_hash == _digest(token)))


class RateLimiter:
    """Sliding window per key, in memory. Enough for one instance; use Redis for several."""

    def __init__(self, limit: int, window_seconds: int = 60):
        self.limit, self.window = limit, window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        current, hits = time.monotonic(), self._hits[key]
        while hits and hits[0] < current - self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            raise TwiggyError("RATE_LIMITED", "Too many requests, please wait a minute", 429)
        hits.append(current)
