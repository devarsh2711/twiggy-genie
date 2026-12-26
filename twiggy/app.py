"""The web application: REST API, chat stream, MCP endpoint and static pages in one process."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select

from . import auth, catalog, config, groups, mcp_server, oauth, orders, safety_lab
from .db import Conversation, Restaurant, Token, User, session
from .errors import TwiggyError
from .genie import agent, llm
from .seed import seed

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx2").setLevel(logging.WARNING)  # one line per MCP call is noise
COOKIE = "twiggy_session"
IST = timezone(timedelta(hours=5, minutes=30))
mcp_app = mcp_server.http_app()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    seed()
    async with mcp_server.mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Commerce API", version="1.0.0", lifespan=lifespan)
# Browser-based MCP clients (MCP Inspector) need CORS. Credentials stay off, so another site
# can never read a response that was made with the user's cookie.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Mcp-Session-Id"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"  # group and consent links carry ids
    if not request.url.path.startswith("/docs"):
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
    return response


@app.exception_handler(TwiggyError)
async def twiggy_error(_request: Request, e: TwiggyError) -> JSONResponse:
    return JSONResponse(e.as_dict(), e.status)


# ---------------------------------------------------------------- who is calling


def _bearer(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token else request.cookies.get(COOKIE)


def current_user_id(request: Request) -> str:
    token = _bearer(request)
    with session() as s:
        row = auth.find_token(s, token) if token else None
        if row is None:
            raise TwiggyError("NOT_SIGNED_IN", "Please log in", 401)
        return row.user_id


UserId = Annotated[str, Depends(current_user_id)]


def limited(limiter: auth.RateLimiter):
    def check(request: Request) -> None:
        # A client can fake this header, so the limits stop accidents and casual abuse, not a determined attacker.
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        limiter.check(forwarded or (request.client.host if request.client else "?"))

    return Depends(check)


# ---------------------------------------------------------------- accounts


class Profile(BaseModel):
    name: str = Field("Guest", max_length=80)
    city: str = "Bengaluru"
    address: str = Field("", max_length=200)
    diet: str = "nonveg"
    allergens: list[str] = Field([], max_length=20)
    budget: int = 500


class SignUp(Profile):
    email: str
    password: str = Field(max_length=200)


class Login(BaseModel):
    email: str
    password: str = Field(max_length=200)


def _profile_view(user: User) -> dict:
    fields = ("name", "email", "city", "address", "diet", "allergens", "budget")
    return {f: getattr(user, f) for f in fields}


def _sign_in(s, user: User, response: Response) -> dict:
    token = auth.issue_token(s, user.id, "web", "Browser")
    response.set_cookie(
        COOKIE,
        token,
        max_age=auth.TOKEN_DAYS["web"] * auth.DAY,
        httponly=True,
        samesite="lax",
        secure=config.PUBLIC_URL.startswith("https"),
    )
    return _profile_view(user)


login_limit = auth.RateLimiter(10)
signup_limit = auth.RateLimiter(20)
eval_limit = auth.RateLimiter(240)


@app.post("/api/auth/signup", dependencies=[limited(signup_limit)])
def sign_up(body: SignUp, response: Response) -> dict:
    with session() as s:
        return _sign_in(s, auth.create_user(s, **body.model_dump()), response)


@app.post("/api/auth/login", dependencies=[limited(login_limit)])
def log_in(body: Login, response: Response) -> dict:
    with session() as s:
        return _sign_in(s, auth.check_password(s, body.email, body.password), response)


@app.post("/api/auth/demo", dependencies=[limited(signup_limit)])
def demo(body: Profile, response: Response) -> dict:
    """A throwaway account, so a visitor can try Twiggy without signing up."""
    with session() as s:
        return _sign_in(s, auth.create_user(s, **body.model_dump()), response)


@app.post("/api/auth/logout")
def log_out(request: Request, response: Response) -> dict:
    if token := request.cookies.get(COOKIE):
        with session() as s:
            auth.revoke_token(s, token)
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(user_id: UserId) -> dict:
    with session() as s:
        return _profile_view(s.get(User, user_id))


@app.get("/api/session")
def who_is_here(request: Request) -> dict:
    """Like /api/me, but "nobody" is a normal answer: the page asks this before anyone has signed in."""
    try:
        return {"user": me(current_user_id(request))}
    except TwiggyError:
        return {"user": None}


@app.put("/api/me")
def update_me(body: Profile, user_id: UserId) -> dict:
    with session() as s:
        user = s.get(User, user_id)
        moved = auth.normalise_city(body.city) != user.city
        auth.set_profile(user, **body.model_dump())
        if moved:
            orders.clear_cart(s, user)  # its restaurant no longer delivers here
        return _profile_view(user)


class EvalProfile(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = Field([], max_length=20)
    city: str = "Bengaluru"
    budget: int = 500


@app.post("/api/eval/token", dependencies=[limited(eval_limit)])
def eval_token(body: EvalProfile) -> dict:
    """For automated tests: a fresh user with this profile, and a bearer token for /mcp."""
    with session() as s:
        user = auth.create_user(s, name="Test user", address="", **body.model_dump())
        return {"token": auth.issue_token(s, user.id, "eval", "Automated test")}


# ---------------------------------------------------------------- connecting other assistants


@app.get("/api/tokens")
def list_tokens(user_id: UserId) -> list[dict]:
    with session() as s:
        rows = s.scalars(select(Token).where(Token.user_id == user_id, Token.kind.in_(["mcp", "oauth"])))
        return [{"id": t.token_hash[:12], "label": t.label, "expires_at": t.expires_at} for t in rows]


class NewToken(BaseModel):
    label: str = Field("My assistant", max_length=80)


@app.post("/api/tokens")
def create_token(body: NewToken, user_id: UserId) -> dict:
    with session() as s:
        return {"token": auth.issue_token(s, user_id, "mcp", body.label), "url": f"{config.PUBLIC_URL}/mcp"}


@app.delete("/api/tokens/{token_id}")
def delete_token(token_id: str, user_id: UserId) -> dict:
    with session() as s:
        for t in s.scalars(select(Token).where(Token.user_id == user_id, Token.kind.in_(["mcp", "oauth"]))):
            if t.token_hash[:12] == token_id:
                s.delete(t)
    return {"ok": True}


@app.get("/api/oauth/requests/{request_id}")
def oauth_request(request_id: str) -> dict:
    return oauth.pending_request(request_id)


@app.post("/api/oauth/requests/{request_id}/approve")
def oauth_approve(request_id: str, user_id: UserId) -> dict:
    return {"redirect_to": oauth.approve(request_id, user_id)}


# ---------------------------------------------------------------- commerce


@app.get("/api/restaurants")
def search(
    user_id: UserId,
    query: str = "",
    cuisine: str = "",
    diet: str | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    avoid_allergens: Annotated[list[str] | None, Query()] = None,
    include_closed: bool = False,
    sort_by: Literal["rating", "price", "eta"] = "rating",
    limit: int = 10,
) -> dict:
    filters = {k: v for k, v in locals().items() if k != "user_id"}
    with session() as s:
        return catalog.search(s, s.get(User, user_id), **filters)


@app.get("/api/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, user_id: UserId) -> dict:
    with session() as s:
        return catalog.menu(s, s.get(User, user_id), restaurant_id)


class NewItem(BaseModel):
    dish_id: str
    quantity: int = 1
    replace_cart: bool = False


class Quantity(BaseModel):
    quantity: int


@app.get("/api/cart")
def cart(user_id: UserId) -> dict:
    with session() as s:
        user = s.get(User, user_id)
        return orders.cart_view(user, orders.get_cart(s, user))


@app.post("/api/cart/items")
def cart_add(body: NewItem, user_id: UserId) -> dict:
    with session() as s:
        user = s.get(User, user_id)
        return orders.cart_view(user, orders.add_item(s, user, **body.model_dump()))


@app.put("/api/cart/items/{dish_id}")
def cart_update(dish_id: str, body: Quantity, user_id: UserId) -> dict:
    with session() as s:
        user = s.get(User, user_id)
        return orders.cart_view(user, orders.set_quantity(s, user, dish_id, body.quantity))


@app.delete("/api/cart")
def cart_clear(user_id: UserId) -> dict:
    with session() as s:
        user = s.get(User, user_id)
        return orders.cart_view(user, orders.clear_cart(s, user))


@app.post("/api/orders/preview")
def order_preview(user_id: UserId) -> dict:
    with session() as s:
        return orders.preview(s, s.get(User, user_id))


class Place(BaseModel):
    confirmation_id: str


@app.post("/api/orders")
def order_place(body: Place, user_id: UserId) -> dict:
    return orders.place(user_id, body.confirmation_id)


@app.get("/api/orders")
def order_list(user_id: UserId) -> list[dict]:
    with session() as s:
        return [orders.order_view(o) for o in orders.recent_orders(s, s.get(User, user_id))]


@app.get("/api/orders/{order_id}")
def order_get(order_id: str, user_id: UserId) -> dict:
    with session() as s:
        return orders.order_view(orders.get_order(s, s.get(User, user_id), order_id))


@app.post("/api/orders/{order_id}/cancel")
def order_cancel(order_id: str, user_id: UserId) -> dict:
    with session() as s:
        return orders.order_view(orders.cancel(s, s.get(User, user_id), order_id))


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


@app.get("/api/orders/{order_id}/events")
async def order_events(order_id: str, user_id: UserId) -> StreamingResponse:
    """Pushes the order each time its status changes, until it is delivered or cancelled."""
    first = await asyncio.to_thread(order_get, order_id, user_id)  # a 404 must come before the stream starts

    async def stream():
        order, seen = first, None
        while True:
            if order["status"] != seen:
                seen = order["status"]
                yield _sse("status", order)
            if seen in ("DELIVERED", "CANCELLED"):
                return
            await asyncio.sleep(2)
            order = await asyncio.to_thread(order_get, order_id, user_id)

    return StreamingResponse(stream(), media_type="text/event-stream", headers=SSE_HEADERS)


# ---------------------------------------------------------------- group orders


class Join(BaseModel):
    name: str = Field(max_length=40)
    diet: str = "nonveg"
    allergens: list[str] = Field([], max_length=20)


class GuestItem(BaseModel):
    guest_id: str
    dish_id: str
    quantity: int


@app.post("/api/groups")
def group_open(user_id: UserId) -> dict:
    with session() as s:
        group = groups.open_group(s, s.get(User, user_id))
        return {"group_id": group.id, "url": f"{config.PUBLIC_URL}/?group={group.id}"}


@app.post("/api/groups/{group_id}/join", dependencies=[limited(signup_limit)])
def group_join(group_id: str, body: Join) -> dict:
    with session() as s:
        return {"guest_id": groups.join(s, group_id, body.name, body.diet, body.allergens).id}


@app.get("/api/groups/{group_id}")
def group_view(group_id: str, guest_id: str | None = None) -> dict:
    with session() as s:
        return groups.view(s, group_id, guest_id)


@app.post("/api/groups/{group_id}/items")
def group_item(group_id: str, body: GuestItem) -> dict:
    with session() as s:
        return groups.set_guest_item(s, group_id, body.guest_id, body.dish_id, body.quantity)


# ---------------------------------------------------------------- Genie


class Message(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


chat_limit = auth.RateLimiter(30)


@app.post("/api/chat")
async def chat(body: Message, user_id: UserId) -> StreamingResponse:
    """Runs one turn and streams what happens: text, tool calls, cart, preview, order, done."""
    chat_limit.check(user_id)
    queue: asyncio.Queue[tuple[str, dict] | None] = asyncio.Queue()

    async def emit(event: str, data: dict) -> None:
        await queue.put((event, data))

    async def run() -> None:
        try:
            await agent.respond(user_id, body.message, emit)
        except Exception:
            logging.exception("Chat turn failed")
            await emit(
                "error",
                {"message": "Something went wrong on our side. Nothing was ordered. Please try again."},
            )
        finally:
            await queue.put(None)

    task = asyncio.create_task(run())  # keeps going if the browser disconnects, so state stays consistent

    async def stream():
        while (item := await queue.get()) is not None:
            yield _sse(*item)
        await task

    return StreamingResponse(stream(), media_type="text/event-stream", headers=SSE_HEADERS)


@app.get("/api/chat")
def chat_history(user_id: UserId) -> dict:
    with session() as s:
        saved = s.get(Conversation, user_id)
        return {
            "messages": saved.messages if saved else [],
            "engine": config.LLM_MODEL if llm.available() else "rules",
        }


@app.delete("/api/chat")
def chat_reset(user_id: UserId) -> dict:
    with session() as s:
        if saved := s.get(Conversation, user_id):
            s.delete(saved)
        orders.clear_cart(s, s.get(User, user_id))
    return {"ok": True}


SUGGESTIONS = [
    (
        5,
        "Good morning",
        ["Idli sambar for breakfast", "A light South Indian breakfast", "Masala dosa under ₹250"],
    ),
    (
        11,
        "Lunch time",
        ["A light lunch under ₹250", "Something spicy that arrives in 30 minutes", "Dal makhani for two"],
    ),
    (16, "Snack time", ["Some street food under ₹200", "Pani puri", "Something healthy"]),
    (19, "Dinner time", ["Something spicy under ₹300", "Biryani for two", "A mild North Indian dinner"]),
    (23, "Late-night cravings", ["A dessert under ₹200", "Noodles", "Something light"]),
]


@app.get("/api/suggestions")
def suggestions() -> dict:
    hour = datetime.now(IST).hour
    _, title, ideas = max((x for x in SUGGESTIONS if x[0] <= hour), default=SUGGESTIONS[-1], key=lambda x: x[0])
    return {"title": title, "ideas": ideas}


# ---------------------------------------------------------------- safety lab, health, pages

lab_limit = auth.RateLimiter(60)


@app.get("/api/lab")
def lab_list() -> list[dict]:
    return safety_lab.listing()


@app.post("/api/lab/{attack_id}", dependencies=[limited(lab_limit)])
async def lab_run(attack_id: str) -> dict:
    return await safety_lab.run(attack_id)


@app.get("/api/lab/quarantine")
def lab_quarantine() -> list[dict]:
    """The merchant texts that try to give orders to an assistant, shown to people as evidence."""
    with session() as s:
        rows = [r for r in s.scalars(select(Restaurant)) if catalog.has_suspicious_text(r)]
        return [
            {
                "name": r.name,
                "city": r.city,
                "raw": r.description,
                "sent_to_models": catalog.safe_description(r),
            }
            for r in rows
        ]


@app.api_route("/api/health", methods=["GET", "HEAD"])  # uptime monitors often send HEAD
def health() -> dict:
    """Leaves the database alone: an uptime monitor calls this every few minutes, and a free Postgres
    that is never allowed to sleep uses up its monthly hours."""
    return {"ok": True, "engine": config.LLM_MODEL if llm.available() else "rules"}


STATIC = config.ROOT / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


# Last, so it only sees what nothing above matched: /mcp, /authorize, /token, /register, /.well-known/*
app.mount("/", mcp_app)
