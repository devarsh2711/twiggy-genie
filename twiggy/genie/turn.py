"""One chat turn: the MCP connection, what has changed so far, and the events sent to the browser."""

import json
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from .. import config
from .policy import Limits


def _enforce(tool: str, args: dict[str, Any], limits: Limits) -> dict[str, Any]:
    """Add what the user said to the tool call, whether or not the planner remembered to."""
    if tool not in ("search_restaurants", "add_to_cart"):
        return args
    args = dict(args)
    if limits.avoid:
        args["avoid_allergens"] = sorted({*(args.get("avoid_allergens") or []), *limits.avoid})
    if limits.diet:
        args["diet"] = limits.diet
    if limits.max_total and tool == "add_to_cart":
        args["max_total"] = limits.max_total
    if limits.max_total and tool == "search_restaurants":
        args["max_price"] = min(args.get("max_price") or limits.max_total, limits.max_total)
    if limits.max_eta and tool == "search_restaurants":
        args["max_eta_minutes"] = min(args.get("max_eta_minutes") or limits.max_eta, limits.max_eta)
    return args


Emit = Callable[[str, dict], Awaitable[None]]


class ToolFailed(Exception):
    """The server refused, with a reason. `code` is what decisions are based on."""

    def __init__(self, code: str, message: str, details: dict):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details


class Turn:
    def __init__(self, client: Client, emit: Emit, state: dict):
        self.client, self._emit, self.state = client, emit, state
        self.limits = Limits()  # what the user stated; added to every search and add_to_cart below
        self.reply = ""
        self.cart: dict | None = None
        self.cart_changed = False
        self.preview: dict | None = None
        self.order: dict | None = None
        self.stats = {"tool_calls": 0, "tokens_in": 0, "tokens_out": 0, "engine": "policy"}

    async def ask_again(self, total: int) -> None:
        """Tell the browser to show the buttons for a second yes."""
        await self._emit("ask_again", {"total": total})

    async def say(self, text: str) -> None:
        self.reply += text
        await self._emit("text", {"text": text})

    async def call(self, tool: str, **args: Any) -> dict:
        args = _enforce(tool, args, self.limits)
        args = {k: v for k, v in args.items() if v not in (None, "", [])}
        self.stats["tool_calls"] += 1
        call_id = self.stats["tool_calls"]
        await self._emit("tool_start", {"id": call_id, "tool": tool, "args": args})
        started = time.perf_counter()
        result = await self.client.call_tool(tool, args)
        ms = round((time.perf_counter() - started) * 1000)
        text = result.content[0].text if result.content else ""
        if result.is_error:
            error = _read_error(text)
            await self._emit("tool_end", {"id": call_id, "ok": False, "ms": ms, "summary": error.message})
            raise error
        data = result.structured_content or json.loads(text)
        await self._emit("tool_end", {"id": call_id, "ok": True, "ms": ms, "summary": summarise(tool, data)})
        await self._remember(tool, args, data)
        return data

    async def _remember(self, tool: str, args: dict, data: dict) -> None:
        if tool in ("add_to_cart", "update_cart"):
            self.cart_changed = True
            self.state["pending"] = None  # the old confirmation no longer matches the cart
            self.state["last_dish"] = args["dish_id"] if args.get("quantity", 1) else None
        if tool in ("add_to_cart", "update_cart", "view_cart"):
            self.cart = data
            await self._emit("cart", data)
        elif tool == "preview_order":
            self.preview, self.cart = data, data["cart"]
            self.state["pending"] = data["confirmation_id"]
            await self._emit("preview", data)
        elif tool in ("place_order", "cancel_order", "track_order"):
            self.order = data
            await self._emit("order", data)


def _read_error(text: str) -> ToolFailed:
    try:
        error = json.loads(text)["error"]
        return ToolFailed(error["code"], error["message"], error)
    except (ValueError, KeyError, TypeError):
        return ToolFailed("BAD_REQUEST", text[:300], {})  # e.g. an argument outside the schema


def summarise(tool: str, data: dict) -> str:
    """One readable line for the tool trace."""
    if tool == "search_restaurants":
        left_out = data["left_out_as_unsafe"]["count"]
        extra = f", {left_out} unsafe dishes left out" if left_out else ""
        return f"{data['total_restaurants']} restaurants match{extra}"
    if tool == "get_menu":
        return f"{len(data['dishes'])} dishes at {data['restaurant']['name']}"
    if tool == "preview_order":
        return f"₹{data['total']:,}, {len(data['safety_checks'])} safety checks passed"
    if tool in ("place_order", "track_order", "cancel_order"):
        return f"{data['order_id'][:10]}… is {data['status']}"
    if tool == "get_usual":
        return f"{len(data['usual'])} regular dishes"
    count = sum(i["quantity"] for i in data["items"])
    return f"{count} item{'' if count == 1 else 's'}, ₹{data['total']:,}"


@asynccontextmanager
async def mcp_client(token: str):
    """Genie connects to our server the way any other assistant does: over HTTP, with a bearer token."""
    headers = {"Authorization": f"Bearer {token}"}
    async with (
        httpx2.AsyncClient(headers=headers, timeout=30) as http,
        Client(streamable_http_client(config.INTERNAL_MCP_URL, http_client=http)) as client,
    ):
        yield client
