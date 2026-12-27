# Architecture

```mermaid
flowchart LR
  A[Claude, Cursor, Inspector] -- bearer token --> M
  W[Web page] -- cookie --> G[Genie agent]
  W -- cookie --> R[REST API]
  F[Friend's group link] --> R
  G -- bearer token over HTTP --> M[MCP server /mcp]
  G -. chooses tools .-> L[Gemini, then Groq]
  G -. if none is available .-> B[Backup rules]
  M --> C[commerce.py]
  R --> C
  C --> P[guardrails.py]
  C --> D[(Postgres)]
  C --> S[Order simulator]
  S -- status events --> W
```

Genie calls the MCP server over HTTP with the user's own token, like any outside client. The MCP tools and the REST API are both thin layers over `commerce.py`, so every path meets the same rules.

| File | Job |
|---|---|
| `app/commerce.py` | Search, cart, preview, place, track, cancel |
| `app/guardrails.py` | Diet and allergen rules, as pure functions |
| `app/mcp_server.py` | The 8 tools and their schemas |
| `app/agent.py` | One chat turn: code steps, LLM loop, preview |
| `app/nlu.py` | Reads limits, yes/no and actions from text |
| `app/llm.py` | Streaming and failover between models |
| `app/backup_agent.py` | Rules used when no LLM is available |
| `app/simulator.py` | Order status over time |
| `app/auth.py`, `app/main.py` | Accounts, REST, live events, groups |

## Data model

```mermaid
erDiagram
  USERS ||--o{ CART_ITEMS : has
  USERS ||--o{ CONFIRMATIONS : receives
  USERS ||--o{ ORDERS : places
  USERS ||--o| CONVERSATIONS : has
  USERS ||--o{ MESSAGES : writes
  USERS ||--o{ GROUP_CARTS : shares
  RESTAURANTS ||--o{ DISHES : sells
  DISHES ||--o{ CART_ITEMS : "is in"
  CONFIRMATIONS ||--o| ORDERS : "is spent on"
  ORDERS ||--|{ ORDER_ITEMS : contains
  ORDERS ||--|{ ORDER_EVENTS : logs
```

Every cart, confirmation and order row has a `user_id`, which always comes from the token and never from a request argument. Order items copy the name and price, so a menu change cannot rewrite an old order.

## The confirmation flow

`preview_order` stores a random id with the user, a fingerprint of the cart, prices and address, and a 10-minute expiry. `place_order` accepts only that id and refuses it if it is unknown, someone else's, used, expired, or if the cart changed. It then checks diet, allergens and opening again.

The id is spent with `UPDATE ... WHERE used_at IS NULL`, in the same transaction that creates the order. Of five simultaneous calls, one wins.

**Why this is in code:** a prompt is a request, and an LLM can forget it or be talked out of it. A missing database row cannot be talked into existing.

**Above ₹2,000**, the first `place_order` is refused and returns a new id. Only that second id places the order.

**What the server cannot prove** is that an outside assistant really asked its user. It can only force the preview step. In Genie we control both sides, so the LLM is never given `place_order`: code calls it, and only when the whole message right after a preview is a yes.

## How Genie decides to ask or act

1. **Code handles the certain cases** without an LLM: yes, no, greetings, "make it two" with an empty cart, and "something nice", which gives nothing to search on.
2. **Any usable detail means act**: a dish, cuisine, taste, price, time, diet or meal. A wrong guess is cheap, because the user sees a preview first.
3. **The LLM decides the rest**, with a prompt rule to ask at most one question.
4. **Code finishes the turn.** Any cart change ends with a preview, even if the LLM forgot.
5. **Code handles "the first one".** The options are saved in the order the reply names them, so the choice always matches what the user read.

## Guardrails

| Risk | Defence in code |
|---|---|
| Allergen or diet | Checked on add, preview and place. Tool arguments can only make rules stricter |
| "Under 300", "no peanuts" said in chat | Read by `nlu.py` and added to every tool call, whatever the LLM sends |
| Injected restaurant text | MCP tools never return descriptions. No tool accepts an address or a "skip confirmation" flag |
| LLM claims it ordered | The sentence is removed unless code placed the order |
| Dish not labelled for an allergy | The preview says the menu does not label it |

## Trade-offs

- **`is_open` decides whether a restaurant is open.** The dataset README says so. `open_hours` is shown but not enforced, since the two can disagree.
- **ETA** is prep time plus travel: straight-line distance × 1.3 at 25 km/h. No traffic. For a cart, the slowest dish counts.
- **Delivery is free**, so "under ₹300" means the full amount paid.
- **One restaurant per order**, as in most delivery apps.
- **One server process.** Live events and simulator timers live in memory. More processes would need Redis or Postgres LISTEN/NOTIFY.
- **The simulator is based on elapsed time**, so an order is still correct after the free server sleeps. There is no polling, which also lets the database sleep.
- **The menu is cached in memory** because it never changes while running. An admin page would need cache refresh.
- **Backup rules instead of an error page.** Free LLM quotas are small, and the link must work for weeks. The page shows which engine answered.
- **Tables are created at startup**, without migrations. Alembic would come first in a real product.
- **Bearer tokens, not OAuth.** The brief asks for bearer tokens. Clients that support only OAuth need a bridge.
- **In group orders the host's rules apply to everyone**, plus each friend's own allergens. It is strict, but simple and safe.
