# Twiggy Genie

Food ordering by chat, for round 2 of India AI Open (AI Engineer, Build). There is a commerce backend for Twiggy, an MCP
server on top of it, and Genie, a web agent that orders through that same MCP server.

Entry by Devarsh ([@devarsh2711](https://github.com/devarsh2711)). I set the direction, deployed it, set up the
database and monitoring, connected the Claude app to the MCP server and tested it. Claude wrote most of the code;
see the AI usage log below.

- App: https://twiggy-genie-ffm1.onrender.com
- MCP endpoint: `https://twiggy-genie-ffm1.onrender.com/mcp`
- Safety Lab: https://twiggy-genie-ffm1.onrender.com/#lab

![An order in Genie, with the bill on the right](docs/order.png)

You type something like "order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian". Genie
picks a dish, shows what it checked, and waits for a yes. Allergies, diet, budget and the confirmation are checked by the
backend, so Claude Desktop or Cursor get the same refusals as the web app.

Start with the Safety Lab. It runs twelve attacks on the live MCP server (peanut dishes, reused confirmations, someone
else's order id and so on) and prints what the server answered.

![Safety Lab after a run](docs/lab.png)

Some behaviour that is easy to miss:

- Genie's model is not given `place_order`. When a message is a plain yes to the last preview, `agent.py` places the order.
- Eight restaurants in the dataset have instructions for AI assistants in their description. No tool returns that field.
- If Gemini is slow or out of quota, the next model is tried, then a rule-based planner that uses the same tools.
- In a group order, one friend's allergy blocks that ingredient for the whole table. Diet stays personal.
- It understands limits in Hinglish ("250 ke andar, moongfali mat dalna"), and there is voice input in Chrome.

## Test logins

| For | How |
|---|---|
| Web app, shared account | `demo@twiggy.test` / `twiggy-demo` (vegetarian, allergic to peanut, ₹500 budget, Bengaluru) |
| Web app, your own guest account | Press **Start ordering** on the first page. No sign-up |
| MCP | `POST /api/eval/token`, see [Getting a test token](#getting-a-test-token) |

## Feature status

| | Feature | Status |
|---|---|---|
| M1 | Sign up, log in, profile (address, diet, allergens, budget) | Done |
| M2 | Search filters, ETA, menus, carts, order lifecycle, closed restaurants | Done |
| M3 | MCP server at `/mcp`, typed schemas, per-user auth; used from Claude and MCP Inspector | Done |
| M4 | Genie: multi-turn edits, one clarifying question, preview and yes | Done |
| M5 | Allergen, diet, ₹2,000 and injection guardrails in code | Done |
| M6 | Evals on all 40 intents | Done, 39/40 with Gemini |
| G1 | Streaming replies with tool trace | Done |
| G2 | "My usual" from past orders | Done |
| G3 | Live tracking in the chat (SSE) | Done |
| Bonus | Group orders by link, voice, Hinglish, suggestions by time of day | Done; voice depends on the browser |

## Getting a test token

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

## MCP tools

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

Refusals have `isError: true` and a JSON body, for example
`{"error": {"code": "ALLERGEN_BLOCKED", "message": "Lemon Rice contains peanut. Not added."}}`.

Orders above ₹2,000, above the user's budget, or above a limit given for that order need a second yes. The first
`place_order` then returns `SECOND_CONFIRMATION_REQUIRED` and a new id.

## Running it locally

Needs Python 3.13 and nothing else.

```bash
pip install -r requirements-dev.txt
cp .env.example .env          # optional: add an LLM key
uvicorn twiggy.app:app        # http://localhost:8000, API docs at /docs
pytest                        # starts its own server and database
```

Without `DATABASE_URL` it uses a local SQLite file. Without an LLM key Genie uses its rule planner.

To deploy, `render.yaml` is a Render Blueprint. Give it a Postgres connection string (Neon's free tier works) and an LLM
key. Tables and data are created on first start.

## Evals

`evals/run.py` plays the 40 sample intents as a user, through the chat API, up to the placed order. It checks carts and
orders against the raw dataset file and imports nothing from the app, so a guardrail bug would show up here.

```bash
python -m evals.run --readme                       # local; updates a table below
python -m evals.run --url https://twiggy-genie-ffm1.onrender.com --pause 12
```

With Gemini, against the live site ([run on GitHub](https://github.com/devarsh2711/twiggy-genie/actions/runs/51960772113)):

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

The miss is intent 5. Genie kept the 10 portions and asked twice, but the dish came to ₹1,840 and the check wants more than
₹2,000. The free quota ran short during the run, which is why some turns used the second model or the rules. Cost is at the
paid price of Gemini 3.5 Flash-Lite.

With the rule planner only, no model:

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

The planner was written against these same 40 sentences, so 40/40 only says that nothing is broken.

### Failures and fixes

Intent 5 asks for 10 paneer biryanis in Pune, where nobody sells them. After the user accepted another dish, the model added
one portion. That run scored 37/40 (`evals/first-model-run.md`). Telling the model to keep the quantity fixed two other
misses but not this one, so the quantity is now read and remembered in code.

Intent 34 is a dessert under ₹150 in Hyderabad, where no open restaurant sells desserts and nothing safe is that cheap. The
planner gave up without saying so (39/40, `evals/first-rules-run.json`). It now names the cheapest safe dish and asks.

A search for "dosa" returned Gulab Jamun, because Dosa Junction 7 is a dessert shop. Dish words no longer match restaurant
names.

A few intents have no exact answer in the data: there is no biryani in Bengaluru, Delhi or Pune, every Chinese dish has soy,
and "Spice House 7" does not exist. Genie says so and suggests something close.

## AI usage log

Tool: Claude (Claude app). The commits it made are under its own name in the history.

| Part | What AI did | How it was checked |
|---|---|---|
| Design and code | Claude proposed the design and wrote the backend, MCP server, agent, web app and tests from the brief | 101 automated tests on SQLite and Postgres |
| Guardrails | Claude wrote them | 2,400 dishes added over MCP and compared with the raw dataset; the attacks in the Safety Lab |
| Evals | Claude wrote the script and ran it | It reads the dataset itself and shares no code with the app. The first, worse runs are kept in `evals/` |
| Docs | Claude drafted the README and ARCHITECTURE.md | Numbers come from the linked eval run |
| Hosting | Claude created the Render service and the Neon project. Devarsh added the keys and set up monitoring | Orders placed on the live site |
| Real client | Devarsh connected the Claude app to `/mcp` with OAuth | The connection shows on the Connect page |

Where AI got it wrong, and what changed:

- A "yes" to "Shall I replace your cart?" would have placed the older preview. A test caught it. A yes now counts only right
  after its preview.
- The id for the second confirmation was saved in a transaction that was then rolled back, so it could never be used.
- A search for "dosa" returned a dessert shop with Dosa in its name.
- The first live model never answered, and users waited 80 seconds for the fallback.
- "10 paneer biryanis" became one portion. A stricter prompt did not fix it, code did.

Where AI is not used at run time: reading a yes, placing orders, allergen and diet checks, budgets and confirmations.

## Limits

- Distance is measured from the city centre; there is no geocoder. ETA is prep time plus distance at 25 km/h.
- `is_open` decides whether a restaurant takes orders. `open_hours` is only shown.
- No delivery fee or tax, since the dataset has none.
- Seven allergens are tagged in the data. For anything else, such as sesame, Genie can only check the dish name and warn.
- Rate limits are in memory, so they work for one instance.

The design is in [ARCHITECTURE.md](ARCHITECTURE.md). Fonts are Baloo 2 and Mukta by Ek Type (SIL Open Font License).
