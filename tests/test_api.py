"""Accounts, isolation, MCP over the wire, OAuth, and group orders."""

import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from mcp import Client as McpClient
from mcp.client.streamable_http import streamable_http_client

from twiggy.config import ROOT
from twiggy.seed import TEST_LOGIN, seed

RPC = {"Accept": "application/json, text/event-stream"}


def signup(server, **extra):
    http = httpx.Client(base_url=server)
    email = f"{secrets.token_hex(6)}@example.com"
    r = http.post("/api/auth/signup", json={"email": email, "password": "correct horse", "name": "Asha", **extra})
    return http, email, r


def test_accounts(server):
    http, email, r = signup(server, diet="jain", allergens=["nuts"], city="pune", budget=400)
    assert r.json()["allergens"] == ["peanut", "tree_nut"] and r.json()["city"] == "Pune"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert http.get("/api/me").json()["email"] == email
    other = httpx.Client(base_url=server)
    assert other.get("/api/me").status_code == 401
    assert other.post("/api/auth/login", json={"email": email, "password": "wrong"}).status_code == 401
    assert other.post("/api/auth/login", json={"email": email.upper(), "password": "correct horse"}).status_code == 200
    assert signup(server, email=email)[2].json()["error"]["code"] == "EMAIL_TAKEN"
    http.post("/api/auth/logout")
    assert http.get("/api/me").status_code == 401


def test_the_login_in_the_readme_works(server):
    seed()  # a second start must not fail or create it twice
    assert all(value in (ROOT / "README.md").read_text() for value in TEST_LOGIN.values())
    r = httpx.post(f"{server}/api/auth/login", json=TEST_LOGIN)
    assert r.status_code == 200 and r.json()["allergens"] == ["peanut"]


def test_users_cannot_see_each_other(client):
    a, b = client(city="Bengaluru"), client(city="Bengaluru")
    a.http.post("/api/cart/items", json={"dish_id": "D0001"})
    shown = a.http.post("/api/orders/preview").json()
    assert b.http.post("/api/orders", json={"confirmation_id": shown["confirmation_id"]}).status_code == 404
    order = a.http.post("/api/orders", json={"confirmation_id": shown["confirmation_id"]}).json()
    assert b.http.get(f"/api/orders/{order['order_id']}").status_code == 404
    assert b.cart()["items"] == [] and b.orders() == []


@pytest.mark.parametrize("bad", [{"diet": "carnivore"}, {"city": "Paris"}, {"budget": -5}])
def test_eval_token_rejects_bad_profiles(server, bad):
    assert httpx.post(f"{server}/api/eval/token", json=bad).status_code == 422


def test_mcp_needs_a_token(server):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for headers in ({}, {"Authorization": "Bearer nope"}):
        r = httpx.post(f"{server}/mcp", json=body, headers={**RPC, **headers})
        assert r.status_code == 401 and "www-authenticate" in r.headers


def test_a_browser_session_is_not_an_mcp_token(server):
    http, _, _ = signup(server)
    r = httpx.post(
        f"{server}/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={**RPC, "Authorization": f"Bearer {http.cookies['twiggy_session']}"},
    )
    assert r.status_code == 401


@pytest.mark.parametrize("mode", ["legacy", "auto"])  # clients from before and after the 2026 protocol
def test_a_real_mcp_client_can_order(server, client, mode):
    import anyio
    import httpx2

    async def run():
        headers = {"Authorization": f"Bearer {client(city='Bengaluru').token}"}
        async with (
            httpx2.AsyncClient(headers=headers) as http,
            McpClient(streamable_http_client(f"{server}/mcp", http_client=http), mode=mode) as mcp,
        ):
            tools = {t.name: t for t in (await mcp.list_tools()).tools}
            required = (
                "search_restaurants get_menu add_to_cart view_cart preview_order place_order track_order cancel_order"
            )
            assert set(required.split()) <= set(tools)
            assert all(t.input_schema and t.output_schema and t.description for t in tools.values())
            await mcp.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
            preview = (await mcp.call_tool("preview_order", {})).structured_content
            placed = await mcp.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]})
            assert placed.structured_content["status"] == "PLACED"
            tracked = await mcp.call_tool("track_order", {"order_id": placed.structured_content["order_id"]})
            assert tracked.structured_content["history"][0]["status"] == "PLACED"

    anyio.run(run)


def test_oauth_sign_in(server):
    """What claude.ai or ChatGPT does: register, send the user to our consent page, swap the code for a token."""
    app = httpx.Client(base_url=server)
    redirect = "https://assistant.example/callback"
    registered = app.post("/register", json={"client_name": "Assistant", "redirect_uris": [redirect]}).json()
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {
        "response_type": "code",
        "client_id": registered["client_id"],
        "redirect_uri": redirect,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "xyz",
    }
    consent = app.get("/authorize", params=params).headers["location"]
    request_id = parse_qs(urlsplit(consent).query)["allow"][0]

    assert app.post(f"/api/oauth/requests/{request_id}/approve").status_code == 401  # needs a signed-in user
    user, _, _ = signup(server)
    assert user.get(f"/api/oauth/requests/{request_id}").json()["app"] == "Assistant"
    back = parse_qs(urlsplit(user.post(f"/api/oauth/requests/{request_id}/approve").json()["redirect_to"]).query)
    assert back["state"] == ["xyz"]

    form = {
        "grant_type": "authorization_code",
        "code": back["code"][0],
        "redirect_uri": redirect,
        "client_id": registered["client_id"],
        "client_secret": registered.get("client_secret", ""),
    }
    assert app.post("/token", data={**form, "code_verifier": "x" * 50}).status_code == 400
    token = app.post("/token", data={**form, "code_verifier": verifier}).json()["access_token"]
    assert app.post("/token", data={**form, "code_verifier": verifier}).status_code == 400  # a code works once
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    r = app.post("/mcp", json=body, headers={**RPC, "Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text


def test_group_order(server, client):
    host = client(city="Bengaluru", diet="veg", budget=5000)
    assert host.http.post("/api/groups").status_code == 409  # nothing in the cart yet
    host.http.post("/api/cart/items", json={"dish_id": "D0001"})
    group = host.http.post("/api/groups").json()["group_id"]
    friend = httpx.Client(base_url=f"{server}/api/groups/{group}")
    guest = friend.post("/join", json={"name": "Ravi", "diet": "nonveg", "allergens": ["nuts"]}).json()["guest_id"]

    def put(dish_id, quantity=1):
        return friend.post("/items", json={"guest_id": guest, "dish_id": dish_id, "quantity": quantity})

    assert put("D0003").json()["error"]["code"] == "ALLERGEN_BLOCKED"
    assert put("D0002").status_code == 200  # chicken: fine for Ravi, although the host is vegetarian
    assert put("D0051").status_code == 409  # another restaurant
    # Ravi's allergy now covers the whole table, so the host cannot add nuts either.
    assert host.http.post("/api/cart/items", json={"dish_id": "D0003"}).json()["error"]["code"] == "ALLERGEN_BLOCKED"
    assert [i["added_by"] for i in host.cart()["items"]] == [None, "Ravi"]

    shown = host.http.post("/api/orders/preview").json()
    put("D0002", 2)  # a late change by a guest voids the preview
    r = host.http.post("/api/orders", json={"confirmation_id": shown["confirmation_id"]})
    assert r.json()["error"]["code"] == "CART_CHANGED"
    shown = host.http.post("/api/orders/preview").json()
    order = host.http.post("/api/orders", json={"confirmation_id": shown["confirmation_id"]}).json()
    assert {i["added_by"] for i in order["items"]} == {None, "Ravi"}
    assert friend.get("").status_code in (404, 307)  # the link closes with the order


def test_uptime_monitors_can_use_head(server):
    assert httpx.head(f"{server}/api/health").status_code == 200
    assert httpx.head(server).status_code == 200
