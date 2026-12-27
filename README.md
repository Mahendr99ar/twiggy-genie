# Twiggy Genie

Order food from any AI assistant over MCP, or from Twiggy's own web chat. Say "something spicy under ₹300 in 30 minutes, no peanuts, I'm vegetarian" and Genie finds it, shows the cart, and orders only after you say yes.

Three pieces, one FastAPI app:

- **Commerce API**: restaurants, menus, carts, orders and an order simulator (`/docs` lists the endpoints).
- **MCP server** at `/mcp`: 8 typed tools over Streamable HTTP, one bearer token per user.
- **Genie web app** at `/`: streaming chat, visible tool calls, live cart, live order tracking.

**Live link:** https://twiggy-genie-wcgw.onrender.com

**Test login:** `demo@twiggy.example` / `twiggy-demo-2026` (vegetarian, peanut allergy, Bengaluru). It is shared, so for a private cart sign up, or press **Try without an account**.

The free Render plan sleeps when idle, so the first request can take about a minute.

## Get an MCP test token

```bash
curl -X POST https://twiggy-genie-wcgw.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

This creates a fresh user and returns `{"token": "..."}`. For your own account, log in and open **Connect an assistant**.

**MCP Inspector**

```bash
npx @modelcontextprotocol/inspector --cli https://twiggy-genie-wcgw.onrender.com/mcp --transport http \
  --header "Authorization: Bearer YOUR_TOKEN" --method tools/list
```

**Cursor** (`~/.cursor/mcp.json`)

```json
{"mcpServers": {"twiggy": {"url": "https://twiggy-genie-wcgw.onrender.com/mcp", "headers": {"Authorization": "Bearer YOUR_TOKEN"}}}}
```

**Claude Desktop** (`claude_desktop_config.json`, through the `mcp-remote` bridge)

```json
{"mcpServers": {"twiggy": {"command": "npx", "args": ["-y", "mcp-remote", "https://twiggy-genie-wcgw.onrender.com/mcp", "--header", "Authorization:${AUTH}"], "env": {"AUTH": "Bearer YOUR_TOKEN"}}}}
```

MCP Inspector and the official Python client were tested. The Cursor and Claude Desktop settings follow the same protocol but were not tested here.

## Run it locally

Needs Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env             # Windows: copy .env.example .env
uvicorn app.main:app --port 8000
```

Open http://localhost:8000. With no settings it uses a local SQLite file and the backup agent. Add `GEMINI_API_KEY` or `GROQ_API_KEY` to `.env` to use an LLM.

```bash
python -m pytest -q              # tests, no keys needed
```

## Evals

`evals/run_evals.py` runs all 40 sample intents over HTTP with a fresh user each, then checks the real cart and orders against the raw dataset. It does not reuse the app's guardrail code, so a bug there cannot hide itself.

```bash
python -m evals.run_evals --engine rules --write-readme            # backup agent
python -m evals.run_evals --delay 8 --write-readme                 # LLM; the delay respects free limits
```

### With the LLM (Gemini, then Groq)

<!-- EVAL-AUTO-START -->
| Measure | Result |
|---|---|
| Task success | 24 of 25 (96%) |
| Intents asking for food their city does not sell | 4 |
| Constraint violations | 0 |
| Average tool calls per intent | 3.32 |
| First reply latency | median 3971 ms, p95 10244 ms |
| Cost at paid prices | $0.03912 total, 115535 tokens |
| First message answered by | gemini-3.5-flash-lite: 21, code: 4 |
| Intents retried after a dropped connection | 0 |
| Run | 2026-12-27 16:05 UTC against https://twiggy-genie-wcgw.onrender.com |

Failures:

- Intent 20 (a dessert under 150): did not say the food is unavailable in this city
<!-- EVAL-AUTO-END -->

### Backup agent only (no LLM)

<!-- EVAL-RULES-START -->
| Measure | Result |
|---|---|
| Task success | 40 of 40 (100%) |
| Intents asking for food their city does not sell | 7 |
| Constraint violations | 0 |
| Average tool calls per intent | 2.95 |
| First reply latency | median 64 ms, p95 87 ms |
| Cost at paid prices | $0.0 total, 0 tokens |
| First message answered by | rules: 34, code: 6 |
| Run | 2026-12-27 13:50 UTC against http://127.0.0.1:8000 |

No failures in this run.
<!-- EVAL-RULES-END -->

### What these numbers mean

- The backup agent is tuned on these same intents, so its score shows that the whole flow works. It does not show how well it handles new wording.
- Seven intents ask for food their city does not sell, such as biryani in Pune. There, success means saying so and offering something safe.
- "Spice House 7" (intent 6) is not in the dataset, so the right answer is to say that.

### Failures that changed the code

The first full run passed 34 of 40.

1. **"10 paneer biryanis" in Pune.** Genie said "nothing safe matches", which hid the real reason: no open restaurant there sells it. Search now reports what exists before other filters, and Genie remembers the quantity when it offers alternatives.
2. **The second confirmation was lost.** The MCP SDK adds text in front of our JSON error, so Genie could not read the new confirmation id for orders above ₹2,000. The order was refused safely but could never be completed.
3. **"Chicken biryani" returned a chicken roll** from a place named "Biryani Express". Dish words must now match the dish or its cuisine.

Trying longer conversations by hand found two more: "3 kar do" was read as a plain yes, and a yes to a later question could place an older preview. Both have tests now.

## Feature status

| Item | Status |
|---|---|
| M1 Auth and profile | Done |
| M2 Commerce API | Done |
| M3 MCP server | Done, checked with MCP Inspector and the Python client |
| M4 Genie agent | Done |
| M5 Guardrails in code | Done |
| M6 Evals | Done. 24 of 25 with the LLM on the live link, 40 of 40 with the backup agent |
| G1 Streaming and tool trace | Done |
| G2 Preference memory | Done ("my usual") |
| G3 Live tracking | Done (Server-Sent Events) |
| Bonus: voice | Done in browsers with speech recognition, such as Chrome and Edge |
| Bonus: Hinglish | Done |
| Bonus: group orders | Done, by shared link |
| Bonus: time of day | Done. Weather is not used |

## AI usage log

| Tool | Used for |
|---|---|
| Claude | Wrote most of the code, tests and first drafts of these documents from the brief and my choices of stack, hosting and features |
| Gemini, Groq | Run inside the app as Genie's LLM |

The dish pictures are drawn by `scripts/draw_food.py`. The Anek typeface is open source (see `app/static/fonts/LICENSE`).

See [ARCHITECTURE.md](ARCHITECTURE.md) for the design and trade-offs.
