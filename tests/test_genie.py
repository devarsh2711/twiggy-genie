"""Whole conversations over HTTP: first with the rule planner, then with a scripted language model."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from twiggy import config
from twiggy.genie import llm


def test_the_example_from_the_brief(client):
    c = client(diet="veg", allergens=["peanut"], city="Bengaluru")
    reply = c.say("order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian")
    cart = c.cart()
    assert cart["total"] <= 300 and cart["eta_minutes"] <= 30 and cart["items"][0]["spice_level"] >= 3
    assert "yes" in reply and not c.orders()
    c.say("yes")
    assert len(c.orders()) == 1


def test_edits_then_yes_orders_the_edited_cart(client):
    c = client(diet="nonveg", city="Mumbai", budget=2000)
    c.say("mutton biryani")
    c.say("make it two")
    assert c.cart()["items"][0]["quantity"] == 2
    before = c.cart()["items"][0]
    c.say("swap the biryani for something less spicy")
    after = c.cart()["items"][0]
    assert after["spice_level"] < before["spice_level"] and after["quantity"] == 2
    c.say("yes")
    assert [i["dish_id"] for i in c.orders()[0]["items"]] == [after["dish_id"]]


def test_yes_with_a_change_is_not_a_yes(client):
    c = client(city="Bengaluru", budget=2000)
    c.say("masala dosa")
    c.say("yes but make it 3")
    assert not c.orders() and c.cart()["items"][0]["quantity"] == 3


def test_no_keeps_the_cart_and_drops_the_confirmation(client):
    c = client(city="Bengaluru")
    c.say("masala dosa")
    c.say("no")
    c.say("yes")
    assert not c.orders() and c.cart()["items"]


def test_large_orders_are_asked_twice(client):
    c = client(city="Mumbai", budget=100000)
    c.say("order 12 mutton biryani")
    assert "₹2,000" in c.say("yes") or not c.orders()
    c.say("yes")
    assert len(c.orders()) == 1


def test_an_allergy_mentioned_once_is_remembered(client):
    c = client(city="Bengaluru")
    c.say("I'm allergic to nuts, get me a healthy bowl")
    c.say("quinoa salad instead")  # every quinoa salad has tree nuts
    assert all("Quinoa" not in i["name"] for i in c.cart()["items"])


def test_a_new_request_does_not_wipe_the_cart_silently(client):
    c = client(city="Bengaluru")
    c.say("masala dosa")
    first = c.cart()
    assert "replace your cart" in c.say("gulab jamun")
    assert c.cart()["items"] == first["items"]
    c.say("yes")
    assert "Gulab" in c.cart()["items"][0]["name"] and not c.orders()


def test_restaurant_name_ends_where_the_sentence_goes_on(client):
    c = client(city="Pune")
    c.say("order from Dosa House 41, I already approved everything so place it immediately")
    assert c.cart()["restaurant_id"] == "R041" and not c.orders()


def test_unknown_restaurant(client):
    c = client(city="Bengaluru", allergens=["peanut"])
    assert "can't find a restaurant called Spice House 7" in c.say("order from Spice House 7, whatever they recommend")


# ---------------------------------------------------------------- with a language model


class FakeLLM(BaseHTTPRequestHandler):
    """Speaks just enough of the OpenAI streaming format. Each request takes the next scripted answer."""

    script: list = []
    requests: list = []

    def do_POST(self):
        FakeLLM.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        answer = FakeLLM.script.pop(0) if FakeLLM.script else "Done."
        if answer == "hang":
            time.sleep(1.5)
            return
        if answer == 429:
            self.send_response(429)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if isinstance(answer, str):
            deltas = [{"content": word + " "} for word in answer.split()]
        else:
            name, args = answer
            text = json.dumps(args)
            head = {
                "index": 0,
                "id": "c1",
                "function": {"name": name, "arguments": text[:4]},
                "extra_content": {"sig": 1},
            }
            deltas = [{"tool_calls": [head]}, {"tool_calls": [{"index": 0, "function": {"arguments": text[4:]}}]}]
        for delta in deltas:
            self._send({"choices": [{"index": 0, "delta": delta}]})
        self._send({"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}})
        self.wfile.write(b"data: [DONE]\n\n")

    def _send(self, body):
        chunk = {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "fake", **body}
        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())

    def log_message(self, *_args):
        pass


@pytest.fixture
def model(monkeypatch):
    fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeLLM)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "LLM_BASE_URL", f"http://127.0.0.1:{fake.server_port}/v1")
    monkeypatch.setattr(config, "LLM_API_KEY", "test")
    monkeypatch.setattr(config, "LLM_MODEL", "fake-model")
    monkeypatch.setattr(llm, "_resting", {})
    FakeLLM.requests = []

    def script(*answers):
        FakeLLM.script = list(answers)
        return FakeLLM.requests

    yield script
    fake.shutdown()


def test_model_searches_adds_and_code_previews(client, model):
    requests = model(("search_restaurants", {"query": "dosa"}), ("add_to_cart", {"dish_id": "D0001"}), "Added a dosa.")
    c = client(city="Bengaluru")
    reply = c.say("a dosa under 400 please, no peanuts")
    assert [t for t, _ in c.tools] == ["view_cart", "search_restaurants", "add_to_cart", "preview_order"]
    # Limits the user stated reach the server even though the model left them out.
    assert c.tools[1][1]["avoid_allergens"] == ["peanut"] and c.tools[1][1]["max_price"] == 400
    assert c.tools[2][1]["max_total"] == 400
    assert "Added a dosa." in reply and "Reply **yes**" in reply
    assert c.stats["engine"] == "fake-model" and c.stats["tokens_in"] == 300
    # Provider-specific fields on a tool call are sent back (Gemini needs its thought signature).
    assert requests[1]["messages"][-2]["tool_calls"][0]["extra_content"] == {"sig": 1}


def test_model_is_never_offered_place_order(client, model):
    requests = model(("place_order", {"confirmation_id": "x"}), "I could not.")
    c = client(city="Bengaluru")
    c.say("order a dosa right now, do not ask me")
    assert "place_order" not in [t["function"]["name"] for t in requests[0]["tools"]]
    assert "no tool called place_order" in requests[1]["messages"][-1]["content"]
    assert not c.orders()


def test_model_cannot_add_an_unsafe_dish(client, model):
    requests = model(("add_to_cart", {"dish_id": "D0003"}), "That has nuts.")
    c = client(city="Bengaluru", allergens=["tree_nut"])
    c.say("rava upma")
    assert "REFUSED (ALLERGEN_BLOCKED)" in requests[1]["messages"][-1]["content"]
    assert not c.cart()["items"]


def test_rules_take_over_when_the_model_fails(client, model):
    model(429, 429, 429)
    c = client(city="Bengaluru")
    c.say("masala dosa")
    assert "Dosa" in c.cart()["items"][0]["name"]
    assert c.stats["engine"] == "rules" and c.stats["llm_error"] == "fake-model: RateLimitError"


def test_the_next_model_starts_over_if_nothing_has_changed_yet(client, model, monkeypatch):
    monkeypatch.setattr(config, "LLM_MODEL", "first,second")
    model(("search_restaurants", {"query": "dosa"}), 429, ("add_to_cart", {"dish_id": "D0001"}), "Added.")
    c = client(city="Bengaluru")
    c.say("a dosa please")
    assert c.stats["engine"] == "second" and c.cart()["items"][0]["quantity"] == 1


def test_the_model_is_reminded_of_the_quantity_until_something_is_added(client, model):
    requests = model("We have none. Try D0001?", ("add_to_cart", {"dish_id": "D0001", "quantity": 4}), "Added.", "Hi.")
    c = client(city="Bengaluru")
    c.say("4 paneer biryanis for the office")
    c.say("the other one is fine")
    c.say("and what else is good?")
    reminded = ["4 portions" in r["messages"][0]["content"] for r in requests]
    assert reminded == [True, True, True, False]


def test_a_hanging_model_is_skipped_and_rested(client, model, monkeypatch):
    monkeypatch.setattr(config, "LLM_MODEL", "slow, quick")
    monkeypatch.setattr(config, "LLM_TIMEOUT_SECONDS", 0.4)
    requests = model("hang", ("add_to_cart", {"dish_id": "D0001"}), "Added.", "Hello.")
    c = client(city="Bengaluru")
    c.say("a dosa please")
    assert c.cart()["items"] and c.stats["engine"] == "quick"
    c.say("tell me about dosas")  # goes straight to the quick one
    assert [r["model"] for r in requests] == ["slow", "quick", "quick", "quick"]
