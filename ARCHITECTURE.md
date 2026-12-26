# Architecture

```mermaid
flowchart LR
    subgraph clients [Clients]
        web[Web app]
        ext[Claude, ChatGPT, Cursor...]
    end
    subgraph app [One Python process]
        rest[REST API]
        genie[Genie agent]
        mcp[MCP server /mcp]
        rules[Guardrails, cart, orders, search]
    end
    llm[Any OpenAI-compatible LLM]
    db[(Postgres or SQLite)]

    web -- "cookie" --> rest
    web -- "chat stream" --> genie
    ext -- "bearer token or OAuth" --> mcp
    genie -- "bearer token, over HTTP" --> mcp
    genie <--> llm
    rest --> rules
    mcp --> rules
    rules --> db
```

Genie is an ordinary MCP client of the Twiggy server. It has no private route to the database, so whatever protects outside
assistants protects Genie, and every chat turn tests the MCP server.

## Where things are

| File | Job |
|---|---|
| `guardrails.py` | Diet and allergen rules. Pure functions |
| `catalog.py` | Search, menus, ETA, and what models may see of a restaurant |
| `orders.py` | Cart, confirmations, placement, the delivery simulator, "my usual" |
| `mcp_server.py`, `schemas.py` | The tools and their typed inputs and outputs |
| `auth.py`, `oauth.py` | Accounts, tokens, OAuth sign-in for assistants |
| `groups.py` | Group orders |
| `genie/agent.py` | One chat turn from start to finish |
| `genie/policy.py` | Reading limits, recognising a yes, deciding to ask or act |
| `genie/llm.py`, `genie/planner.py` | The two planners: language model and rules |
| `safety_lab.py` | The attacks behind the public page and `tests/test_safety_lab.py` |

## Why the confirmation id lives in code

A prompt that says "always ask before ordering" is a request. Models forget it, and injected text can argue with it. The
confirmation is a database row that `place_order` must spend:

1. `preview_order` checks the cart and stores a random id with the user, a hash of the exact cart (dishes, prices,
   quantities, people, address), the total and an expiry ten minutes away.
2. `place_order` refuses an id that is unknown, someone else's, used or expired, or whose hash no longer matches the cart.
   It also runs the guardrails and the opening check again, because either may have changed.
3. The id is spent with `UPDATE ... SET used_at WHERE used_at IS NULL`. If two calls race, one matches a row and the other
   does not. `orders.confirmation_id` is also unique, so the database itself rules out a double order.
4. Above ₹2,000, the user's budget or a limit they set for this order, spending the first id yields a second id and no
   order. A client therefore needs two separate calls, with a chance to ask in between.

This does not prove that a person said yes. Claude Desktop could call both tools in a row. `place_order` is marked as
destructive so that clients ask their user. In Genie the model cannot call it at all, see below.

## One Genie turn

```mermaid
flowchart TD
    m[Message] --> y{Reply to a preview?}
    y -- "yes" --> place[Code calls place_order]
    y -- "no" --> stop[Nothing ordered]
    y -- "anything else: the preview is void" --> l[Code reads limits: allergies, diet, price, time, spice]
    l --> v{Anything to go on?}
    v -- "no" --> ask[Code asks one question]
    v -- "yes" --> plan[Model or rules: search and edit the cart]
    plan --> c{Cart changed?}
    c -- "yes" --> prev[Code calls preview_order and shows it]
    c -- "no" --> done[Reply]
```

- The model works in one box only. It is not given `place_order`, and `cancel_order` appears only when the message
  mentions cancelling.
- A yes must be the whole message. "Yes, but make it two" is an edit. It must also answer the preview directly before
  it. An earlier version missed this, and "Shall I replace your cart?" followed by "yes" would have placed the older order.
- Limits the user states are read with patterns and added to every `search_restaurants` and `add_to_cart` call. If the
  model forgets "no peanuts", the server is told anyway. Allergies and diet last for the whole chat; price and time apply
  to the request.

### Ask or act

Adding to a cart is easy to undo, so Genie acts when it has something to search for. It asks when there is
nothing ("something nice"), when the message points at something that is not there ("make it two" with an empty cart), or
when it cannot give exactly what was named ("prawn curry" with a shellfish allergy). It never asks two vague questions in
a row. Ordering is not easy to undo, so it always asks.

### Slow models

On the first live day Gemini 3.8 Flash did not answer at all, and users waited 80 seconds for the
fallback. Now a model may be silent for 8 seconds; then the next one in `LLM_MODEL` is tried, and after that the rule
planner. A model that failed is skipped for a minute, so the next user does not wait for it too.
Only the two Flash-Lite models are listed. The larger Flash models never answered on the free tier and only added waiting.

## Prompt injection

Merchant descriptions are the only untrusted free text in the data. A filter for bad phrases would be a guessing game, so
no tool returns the field at all: `description` in tool results is built from cuisine, city and rating. A pattern match
exists only to list the quarantined texts for people on the Safety Lab page. And if some text did get through, the worst it
could do is change what is suggested: address, allergens and confirmation are outside a model's reach.

## Data model

```mermaid
erDiagram
    USERS ||--o{ TOKENS : "signs in with"
    USERS ||--o| CARTS : has
    USERS ||--o{ CONFIRMATIONS : "is shown"
    USERS ||--o{ ORDERS : places
    USERS ||--o| CONVERSATIONS : has
    USERS ||--o{ GROUPS : hosts
    RESTAURANTS ||--o{ DISHES : serves
    CARTS ||--o{ CART_ITEMS : contains
    DISHES ||--o{ CART_ITEMS : "is in"
    CONFIRMATIONS ||--o| ORDERS : "is spent on"
    ORDERS ||--o{ ORDER_ITEMS : contains
    GROUPS ||--o{ GROUP_GUESTS : invites
    GROUP_GUESTS ||--o{ CART_ITEMS : adds

    USERS { string id PK
            string diet
            json allergens
            int budget }
    CARTS { string user_id PK
            string restaurant_id FK
            json avoid_allergens
            int max_total }
    CONFIRMATIONS { string id PK
            string user_id FK
            string cart_hash
            bool needs_second_yes
            float expires_at
            float used_at }
    ORDERS { string id PK
            string confirmation_id UK
            int total
            float placed_at
            float cancelled_at }
```

`oauth_clients` and `oauth_requests` are left out; they only serve the sign-in flow. The tables are in `twiggy/db.py`.

## Data and isolation

- Every cart, order, confirmation and conversation has a `user_id`. Tools take the user from the token, never from an
  argument. Someone else's order id gets the same answer as a made-up one.
- Passwords use argon2id. Tokens are random, stored as SHA-256 hashes, expire and can be revoked. A browser session is not
  accepted at `/mcp`. Genie gets a token for each turn and revokes it afterwards.
- Order items are snapshots, so later price changes do not rewrite history.

## The simulator

An order's stage is worked out from the time since it was placed. There is no background job to lose when a free host sleeps
or restarts, and tests can ask for the state at any moment. The web app gets changes over server-sent events.

## Trade-offs

- The confirmation is checked in the database on every order. That costs a round trip and makes a double order impossible.
- Merchant descriptions are dropped completely. Harmless ones are lost too, but there is no filter to get past.
- Genie calls the MCP server over HTTP, not the Python functions. Each tool call is slower, and Genie gets no special route.
- Order status is computed from the clock. It survives restarts, but a real kitchen could not push its own updates this way.
- An allergy applies to the whole table in a group order. That can block a dish someone else could eat; it is the safer side.

## What to change next

- Everything runs in one process. Genie would move out first, because it spends its time waiting on the LLM.
- Search loops over one city's dishes (about 500) in Python. With a real catalogue it belongs in SQL.
- The rule planner repeats some of what the model does. It stays because the free quota does run out, and because the evals
  can then run without a key.
