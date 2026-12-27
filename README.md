# Twiggy Genie

[![tests](https://github.com/Mahendr99ar/twiggy-genie/actions/workflows/tests.yml/badge.svg)](https://github.com/Mahendr99ar/twiggy-genie/actions/workflows/tests.yml)

Order food by asking, in Twiggy's own chat or from any AI assistant that supports MCP. Say "something spicy under ₹300 in 30 minutes, no peanuts, I'm vegetarian". Genie finds a dish, shows the cart, and orders only after you say yes.

**Live app:** https://twiggy-genie-wcgw.onrender.com

| To try | Do this |
|---|---|
| Fastest | Press **Try without an account** for a private guest cart |
| Test login | `demo@twiggy.example` / `twiggy-demo-2026` (vegetarian, peanut allergy, Bengaluru; shared by everyone) |
| MCP | Get a token with the command below and connect to `https://twiggy-genie-wcgw.onrender.com/mcp` |

The app runs on a free Render plan. If it has gone to sleep, the first request can fail or take up to a minute. Try again after that.

## What it does

- **Commerce API**: 120 restaurants, 3,000 dishes, carts, orders and an order simulator. `/docs` lists the endpoints.
- **MCP server** at `/mcp`: 8 typed tools over Streamable HTTP, with one bearer token per user.
- **Genie web app** at `/`: streaming chat, visible tool calls, dish cards, a live cart and live order tracking.

Genie calls the same MCP server over HTTP with the user's own token, so the web chat and outside assistants follow the same rules.

## Safety rules live in code

| Rule | How it is enforced |
|---|---|
| Allergens and diet | Checked when a dish is added, previewed and ordered. Requests can make the rules stricter, never looser |
| No order without a yes | `place_order` needs an id that only `preview_order` creates. It belongs to one user and one exact cart, lasts 10 minutes and works once |
| The LLM cannot order | It is never given `place_order`. Code calls it after a clear yes |
| Above ₹2,000 | The first confirmation is refused and a second one is required |
| Limits said in chat | "Under 300" and "no peanuts" are read by code and added to every tool call |
| Injected restaurant text | MCP tools never return descriptions, and no tool accepts an address |

[ARCHITECTURE.md](ARCHITECTURE.md) has the diagram, data model and trade-offs.

## Get an MCP test token

```bash
curl -X POST https://twiggy-genie-wcgw.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

This creates a fresh user and returns `{"token": "..."}`. For your own account, log in and open **Connect an assistant**.

Tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.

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

The server was tested with MCP Inspector and the official Python client. The Cursor and Claude Desktop settings were not tested.

## Run it locally

Needs Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env             # Windows: copy .env.example .env
uvicorn app.main:app --port 8000
```

Open http://localhost:8000. Without any settings it uses a local SQLite file and the backup agent. Add `GEMINI_API_KEY` or `GROQ_API_KEY` to `.env` to use an LLM. [.env.example](.env.example) explains every setting.

```bash
python -m pytest -q              # 69 tests, no keys needed
```

To deploy, create a Render Blueprint from this repo ([render.yaml](render.yaml)) and set `DATABASE_URL` (Neon Postgres), `GEMINI_API_KEY` and `GROQ_API_KEY`.

## Evals

`evals/run_evals.py` runs the sample intents over HTTP with a fresh user each, then checks the real cart and orders against the raw dataset. It does not reuse the app's guardrail code, so a bug there cannot hide itself.

```bash
python -m evals.run_evals --limit 25 --delay 8 --write-readme      # LLM; the delay respects free limits
python -m evals.run_evals --engine rules --write-readme            # backup agent, no keys needed
```

### With the LLM, on the live link

<!-- EVAL-AUTO-START -->
| Measure | Result |
|---|---|
| Task success | 23 of 25 (92%) |
| Intents asking for food their city does not sell | 4 |
| Constraint violations | 0 |
| Average tool calls per intent | 2.92 |
| First reply latency | median 3913 ms, p95 8119 ms |
| Cost at paid prices | $0.03649 total, 107775 tokens |
| First message answered by | gemini-3.5-flash-lite: 21, code: 4 |
| Intents retried after a dropped connection | 0 |
| Run | 2026-12-27 17:06 UTC against https://twiggy-genie-wcgw.onrender.com |

Failures:

- Intent 5 (order 10 paneer biryanis for the office): no cart preview; did not build the large order
- Intent 16 (jain food, gluten free): no cart preview
<!-- EVAL-AUTO-END -->
**All three live runs.** An LLM answers a little differently each time, so one run is not the whole picture. The table above is the latest run.

| Run (UTC, 27 Dec) | Version | Task success | Constraint violations |
|---|---|---|---|
| 16:05 | Before the fixes below | 24 of 25 | 0 |
| 16:54 | After the fixes | 25 of 25 | 0 |
| 17:06 | After the fixes, same code | 23 of 25 | 0 |

In the last run, intents 5 and 16 ended without a cart preview. Nothing unsafe was added or ordered.
**About intent 20.** In the first live run it was marked as a failure (24 of 25), and reading the transcript changed three things:

- **The check was wrong.** Genie did say desserts were unavailable, but in Hinglish, and the check only knew English words. It now knows both.
- **"The first one" added the wrong dish.** Genie suggested Pav Bhaji, but the app picked Pani Puri from its own list. Options are now saved in the order the reply names them, and code handles the choice. The preview had already shown the dish before any order.
- **Genie answered English in Hinglish.** Code now tells the LLM which language to reply in.

Transcripts: [LLM run](evals/results-auto.json), [backup agent run](evals/results-rules.json).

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

- The LLM run covers the first 25 of the 40 sample intents.
- The backup agent is tuned on these same intents. Its score shows that the whole flow works, not how well it handles new wording.
- Some intents ask for food their city does not sell, such as biryani in Pune. There, success means saying so and offering something safe.
- "Spice House 7" (intent 6) is not in the dataset, so the right answer is to say that.

### Failures that changed the code

The first full run, with the backup agent, passed 34 of 40.

1. **"10 paneer biryanis" in Pune.** Genie said "nothing safe matches", which hid the real reason: no open restaurant there sells it. Search now reports what exists before other filters, and Genie remembers the quantity when it offers alternatives.
2. **The second confirmation was lost.** The MCP SDK adds text in front of our JSON error, so Genie could not read the new confirmation id for orders above ₹2,000. The order was refused safely but could never be completed.
3. **"Chicken biryani" returned a chicken roll** from a place named "Biryani Express". Dish words must now match the dish or its cuisine.

Longer conversations by hand found two more: "3 kar do" was read as a plain yes, and a yes to a later question could place an older preview. Both are fixed and have tests.

## Feature status

| Item | Status |
|---|---|
| M1 Auth and profile | Done |
| M2 Commerce API | Done |
| M3 MCP server | Done, checked with MCP Inspector and the Python client |
| M4 Genie agent | Done |
| M5 Guardrails in code | Done |
| M6 Evals | Done, with the LLM on the live link and with the backup agent. See the tables above |
| G1 Streaming and tool trace | Done |
| G2 Preference memory | Done ("my usual") |
| G3 Live order tracking | Done (Server-Sent Events) |
| Bonus: voice | Done in browsers with speech recognition, such as Chrome and Edge |
| Bonus: Hinglish | Done |
| Bonus: group orders | Done, by shared link |
| Bonus: time of day | Done. Weather is not used |

## Tech stack

Python, FastAPI, SQLAlchemy, Postgres on Neon, the official MCP Python SDK, Gemini with Groq as backup, plain HTML, CSS and JavaScript, Render.

If every LLM is unavailable, simple rules make the same tool calls, so the app keeps working. The line above each reply names the engine that answered.

## Next steps

- OAuth, so assistants can connect without pasting a token.
- Database migrations, and evals on wording the app was not tuned on.

## AI usage log

| Tool | Used for |
|---|---|
| Claude | Wrote most of the code, tests and first drafts of these documents, from the brief and my choices of stack, hosting, design and features |
| Gemini, Groq | Run inside the app as Genie's LLM |

The dish pictures are drawn by `scripts/draw_food.py`. The Anek typeface is open source ([license](app/static/fonts/LICENSE)).
