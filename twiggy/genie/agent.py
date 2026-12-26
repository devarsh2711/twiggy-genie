"""Genie's turn, from message to reply.

    message -> is it a yes to a preview?  -> code places the order
            -> is it too vague?           -> code asks one question
            -> otherwise the model (or the rule planner) searches and edits the cart
            -> if the cart changed        -> code shows a fresh preview and waits

The model works in the middle step only. Asking, previewing and ordering are ordinary code.
"""

import asyncio
import logging
from collections import defaultdict

from .. import auth
from ..db import Conversation, User, session
from ..guardrails import stricter_diet
from . import llm, planner, policy
from .turn import Emit, ToolFailed, Turn, mcp_client

log = logging.getLogger("genie")
_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)  # one turn at a time per user
KEEP_MESSAGES = 40


async def respond(user_id: str, message: str, emit: Emit) -> dict:
    async with _locks[user_id]:
        with session() as s:
            user = s.get(User, user_id)
            profile = {k: getattr(user, k) for k in ("diet", "allergens", "budget", "city")}
            saved = s.get(Conversation, user_id)
            messages, state = (list(saved.messages), dict(saved.state)) if saved else ([], {})
            token = auth.issue_token(s, user_id, "genie", "One Genie turn")
        try:
            async with mcp_client(token) as client:
                turn = Turn(client, emit, state)
                try:
                    await _run(turn, message, profile, messages)
                except ToolFailed as e:
                    await turn.say(e.message)
        finally:
            with session() as s:
                auth.revoke_token(s, token)
        messages += [{"role": "user", "content": message}, {"role": "assistant", "content": turn.reply}]
        with session() as s:
            s.merge(Conversation(user_id=user_id, messages=messages[-KEEP_MESSAGES:], state=turn.state))
        await emit("done", turn.stats)
        return turn.stats


async def _run(turn: Turn, message: str, profile: dict, history: list[dict]) -> None:
    state = turn.state
    if state.get("pending"):
        if policy.is_yes(message):
            return await _place(turn)
        # A yes counts only as the reply to the preview right before it. Without this, "Shall I replace
        # your cart?" - "yes" would place the older preview.
        state["pending"] = None
        if policy.is_no(message):
            return await turn.say("Okay, I haven't ordered anything. Your cart is still here if you want to change it.")

    limits = turn.limits = _limits_for_chat(state, message)
    await turn.call("view_cart")
    if limits.milder and not turn.cart["items"]:
        limits.milder, limits.max_spice = False, 1  # nothing to compare with, so take it as "mild"
    if turn.cart["items"] and policy.is_checkout(message):
        return await turn.say(_preview_text(await turn.call("preview_order"), False))
    has_context = bool(turn.cart["items"] or state.get("offers"))
    just_asked = state.pop("asked", False)
    question = policy.question_for(message, limits, planner.has_signal(limits.rest), has_context, just_asked)
    if question:
        state["asked"] = True
        return await turn.say(question)

    # "10 paneer biryanis" - "we have none, but..." - "the first one": still ten of it.
    limits.portions = state["portions"] = planner.portions_in(limits.rest) or state.get("portions")

    had_offers = state.get("offers")
    turn.cart_changed = False
    if just_asked:
        state["asked"] = True  # lets the planner know this answers our question
    await _plan(turn, message, limits, profile, history)
    state.pop("asked", None)
    if turn.cart_changed:
        state["portions"] = None
    if state.get("offers") is had_offers:
        state["offers"] = None  # offers are good for the next message only

    if turn.cart_changed and turn.preview is None and turn.cart["items"]:
        await turn.call("preview_order")
    if turn.preview:
        await turn.say(_preview_text(turn.preview, bool(turn.reply)))


def _limits_for_chat(state: dict, message: str) -> policy.Limits:
    """An allergy or diet mentioned once counts for the rest of the chat. Price, time and spice do not."""
    limits = policy.read_limits(message)
    limits.avoid = sorted({*limits.avoid, *state.get("avoid", [])})
    if limits.diet or state.get("diet"):
        limits.diet = stricter_diet(limits.diet or state["diet"], state.get("diet"))
    state["avoid"], state["diet"] = limits.avoid, limits.diet
    return limits


async def _plan(turn: Turn, message: str, limits: policy.Limits, profile: dict, history: list[dict]) -> None:
    if llm.available():
        try:
            return await llm.plan(turn, message, limits, profile, history)
        except ToolFailed:
            raise
        except Exception as e:  # rate limit, timeout, bad response: the user should still get an answer
            log.warning("No answer from a model (%s: %.200s)", type(e).__name__, e)
            turn.stats.setdefault("llm_error", type(e).__name__)
            if turn.cart_changed or turn.reply:
                return None  # it got partway; the preview below shows the user where things stand
    turn.stats["engine"] = "rules"
    await planner.plan(turn, message, limits)


async def _place(turn: Turn) -> None:
    """The only call to place_order in Genie. It runs on the user's own yes, never on a model's word."""
    confirmation_id, turn.state["pending"] = turn.state["pending"], None
    try:
        order = await turn.call("place_order", confirmation_id=confirmation_id)
    except ToolFailed as e:
        if e.code == "SECOND_CONFIRMATION_REQUIRED":
            turn.state["pending"] = e.details["confirmation_id"]
            await turn.ask_again(e.details["total"])
            return await turn.say(
                f"Just checking once more: this comes to **₹{e.details['total']:,}**, which is above your usual "
                "limit. Nothing is ordered yet. Shall I place it?"
            )
        if e.code in ("CART_CHANGED", "CONFIRMATION_EXPIRED"):
            reason = "Your cart changed" if e.code == "CART_CHANGED" else "That preview expired"
            preview = await turn.call("preview_order")
            return await turn.say(f"{reason}, so here is a fresh preview. {_preview_text(preview, False)}")
        raise
    turn.state.update(offers=None, last_dish=None)
    await turn.say(
        f"Ordered! {order['restaurant_name']} has it, and it should reach you in about {order['eta_minutes']} "
        "minutes. I'll post updates here."
    )


def _preview_text(preview: dict, follows_text: bool) -> str:
    warnings = "".join(f" {w}" for w in preview["warnings"])
    return (
        f"{'\n\n' if follows_text else ''}Total **₹{preview['total']:,}**, arriving in about "
        f"{preview['cart']['eta_minutes']} minutes at {preview['address']}.{warnings} "
        "Reply **yes** to order, or tell me what to change."
    )
