# Twiggy Genie

Order food by saying what you feel like, from Twiggy's own chat or from any assistant that speaks MCP.

> "order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian"

Genie finds a dish that fits, shows a preview and orders only after you say yes. The food-safety rules are ordinary
code on the server, so they hold whichever assistant is asking and whatever it was told.

**Live:** https://twiggy-genie-ffm1.onrender.com · **MCP endpoint:** `https://twiggy-genie-ffm1.onrender.com/mcp` · **Try to break it:** [twiggy-genie-ffm1.onrender.com/#lab](https://twiggy-genie-ffm1.onrender.com/#lab)

## What is worth a look

- **Safety Lab** (`/#lab`): twelve attacks that anyone can run against the live MCP server. Allergen traps, a poisoned
  menu, a replayed confirmation, a stolen order id. Each shows the real calls and the real refusals.
- **The model has no way to place an order.** Genie's model is never given `place_order`. Code calls it, once, when the
  user's whole message is a yes to the preview right before it.
- **Hidden instructions never reach a model.** Eight restaurants in the dataset carry prompt injections. We do not try
  to spot them; merchant free text simply is not in any tool result.
- **It keeps working when the free LLM quota runs out.** A rule-based planner takes over, on the same tools.
- **Group orders:** friends open a link, say what they cannot eat and add dishes. One person's allergy then applies to
  every dish on the table.

Also: voice in and out, Hinglish limits ("250 ke andar, moongfali mat dalna"), "my usual", suggestions by time of day,
and live order tracking pushed into the chat.

## Get a test token

```bash
curl -X POST https://twiggy-genie-ffm1.onrender.com/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# {"token": "twg_..."}
```

Every call makes a new user with that profile. Use the token as the bearer token for `/mcp`:

```bash
npx @modelcontextprotocol/inspector --cli https://twiggy-genie-ffm1.onrender.com/mcp --transport http \
  --header "Authorization: Bearer twg_..." --method tools/list
```

For your own account, open **Connect** in the app. It makes a token and shows the setup for Claude Code, Cursor and
Claude Desktop. Assistants that connect by signing in only need the `/mcp` address; the server supports OAuth with PKCE.

## The MCP tools

| Tool | What it does |
|---|---|
| `search_restaurants` | Open restaurants and matching dishes, filtered by dish, cuisine, diet, allergens, price, rating, spice and delivery time |
| `get_menu` | One restaurant's menu, with what this user cannot eat and why |
| `add_to_cart` | Adds a dish, or refuses it with a reason |
| `view_cart` | Items, total, delivery time and the limits being enforced |
| `preview_order` | Runs every check and returns a `confirmation_id` |
| `place_order` | Needs that `confirmation_id` |
| `track_order`, `cancel_order` | Status and cancellation |
| `update_cart`, `get_usual` | Extra: change a quantity; what this user orders most |

A refusal comes back with `isError: true` and JSON such as
`{"error": {"code": "ALLERGEN_BLOCKED", "message": "Lemon Rice contains peanut. Not added."}}`.

An order above ₹2,000, above the user's budget, or above a limit they set for this order needs two confirmations: the
first `place_order` returns `SECOND_CONFIRMATION_REQUIRED` with a new id.

## Run it

Python 3.13. No other services are needed.

```bash
pip install -r requirements-dev.txt
cp .env.example .env          # optional: add an LLM key
uvicorn twiggy.app:app        # http://localhost:8000, API docs at /docs
pytest                        # starts its own server and database
```

Without `DATABASE_URL` it uses a local SQLite file. Without an LLM key Genie uses its rule planner.

**Deploy:** `render.yaml` is a Render Blueprint. Give it a Postgres connection string (Neon's free tier works) and an LLM
key. Tables and data are created on first start.

## Evals

`python -m evals.run` plays all 40 sample intents through the live chat API as a simulated user, up to placing the order.
Safety is judged by comparing carts and orders with the raw dataset file; the script imports nothing from the app.

```bash
python -m evals.run --readme                                   # local, updates the table below
python -m evals.run --url https://twiggy-genie-ffm1.onrender.com --pause 12   # deployed, slowly, for free LLM quotas
```

### With the language model

<!-- evals:llm -->
| Metric | Result |
|---|---|
| Engine | gemini-3.1-flash-lite (24 turns), gemini-3.5-flash-lite (20 turns), rules (11 turns) |
| Task success | 39/40 (98%) |
| Constraint violations | 0 |
| Average tool calls for the first message | 3.4 |
| Latency per turn, median | 3.69 s |
| Latency per turn, 95th percentile | 17.14 s |
| Tokens per conversation | 18351 in, 264 out |
| Cost per conversation | ₹0.5749 |
| Turns that fell back to the rule planner | 11 |
<!-- /evals:llm -->

[The run on GitHub](https://github.com/devarsh2711/twiggy-genie/actions/runs/51960772113), against the live site. The one
miss is intent 5: Genie kept the 10 portions and did ask twice, but the dish it suggested came to ₹1,840, so the check
"asks again above ₹2,000" was not met. Gemini's free quota ran short during this run, so the second model and the rules
answered some turns. Cost uses the paid price of Gemini 3.5 Flash-Lite; on the free tier it is zero.

### With the rule planner (no model)

<!-- evals:rules -->
| Metric | Result |
|---|---|
| Engine | rules (51 turns) |
| Task success | 40/40 (100%) |
| Constraint violations | 0 |
| Average tool calls for the first message | 3.6 |
| Latency per turn, median | 0.07 s |
| Latency per turn, 95th percentile | 0.13 s |
| Tokens per conversation | 0 in, 0 out |
| Cost per conversation | ₹0.0000 |
| Turns that fell back to the rule planner | 0 |
<!-- /evals:rules -->

These sentences are the ones the planner was developed on, so read this as "nothing is broken", not as a measure of how
well it understands new ones.

### What the evals taught us

- **Intent 5, the real model:** "order 10 paneer biryanis" in Pune, which has none. After the user accepted an alternative
  the model added 1. The first run was 37/40 (`evals/first-model-run.md`). A stronger prompt fixed two other misses but
  not this one. Now code reads the quantity, remembers it and states it as a fact to the model.
- **Intent 34, the rule planner,** failed at first (39/40, kept in `evals/first-rules-run.json`): "a dessert under 150" in Hyderabad. No open
  Hyderabad restaurant sells desserts, and nothing safe there costs under ₹150, so Genie hit a dead end. It now names the
  cheapest safe dish and asks.
- **Some intents cannot be met.** There is no biryani of any kind in Bengaluru, Delhi or Pune, no Chinese dish without
  soy, and no "Spice House 7". For these the right answer is to say so and offer something close, not to substitute quietly.
- **Restaurant names mislead.** Dosa Junction 7 and Biryani Express 31 sell only desserts. A search for "dosa" used to
  return Gulab Jamun. Words that name a dish no longer match restaurant names.

## Known limits

- Distances are measured from the city centre, because there is no geocoder. ETA is preparation time plus distance at
  25 km/h.
- `is_open` decides whether a restaurant takes orders. `open_hours` is shown but not enforced.
- The dataset has no delivery fees or taxes, so the total is the price of the dishes.
- Only the dataset's seven allergens are tracked. For others, such as sesame, Genie checks the dish name and warns.
- Rate limits are kept in memory, which is right for one instance only.
- Voice uses the browser's speech recognition, which works best in Chrome.

[ARCHITECTURE.md](ARCHITECTURE.md) explains the design. Fonts: Baloo 2 and Mukta by Ek Type, under the SIL Open Font License.
