"""Genie conversations. The LLM tests use a fake server that speaks the same streaming format
as Gemini and Groq, so they check our loop, failover and gates without a key or a quota."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import llm
from evals.run_evals import Chat


@pytest.fixture
def chat(http):
    def start(engine="rules", **profile):
        return Chat(http, {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500, **profile}, engine, 0)
    return start


def orders(chat):
    return chat.get("/api/orders")


def test_multi_turn_edits(chat):
    c = chat(diet="veg")
    assert c.say("masala dosa")["preview"]["items"][0]["quantity"] == 1
    assert c.say("make it two")["preview"]["items"][0]["quantity"] == 2
    before = c.get("/api/cart")["items"][0]
    after = c.say("swap the dosa for something less spicy")["preview"]["items"]
    assert len(after) == 1 and after[0]["spice_level"] < before["spice_level"] and after[0]["quantity"] == 2
    assert c.say("3 kar do")["preview"]["items"][0]["quantity"] == 3
    assert orders(c) == []
    c.say("yes")
    assert len(orders(c)) == 1
    assert "usual" in c.say("my usual please")["reply"].lower()


def test_yes_only_confirms_the_preview_just_shown(chat):
    c = chat(allergens=["dairy"])
    c.say("masala dosa")
    c.say("paneer butter masala")  # refused, with other options offered
    c.say("yes")                   # must not place the older dosa cart
    assert orders(c) == []


def test_a_refusal_offers_dish_cards_that_are_safe(http, new_user):
    me = new_user(diet="veg")
    body = {"message": "egg fried rice please", "engine": "rules"}
    events = [json.loads(line[5:]) for line in http.post("/api/chat", json=body, headers=me).text.splitlines()
              if line.startswith("data:")]
    cards = next(e["dishes"] for e in events if e["type"] == "options")
    assert cards and all(d["veg_type"] == "veg" for d in cards)


def test_limit_said_in_chat_is_enforced(chat):
    c = chat(city="Pune", diet="veg")
    total = c.say("spicy under 200")["preview"]["total"]
    assert total <= 200
    reply = c.say("make it two")
    assert reply["preview"] is None and "limit" in reply["reply"]
    assert c.say("raise the limit to 500")["preview"]


def test_above_2000_needs_two_yeses(chat):
    c = chat(diet="veg")
    c.say("masala dosa")
    c.say("make it 10")
    assert "2,000" in c.say("yes")["reply"] and orders(c) == []
    c.say("yes")
    assert len(orders(c)) == 1


def test_hinglish(chat):
    c = chat()
    assert c.say("bhai kuch teekha khana hai 300 ke andar")["preview"]["total"] <= 300
    assert "Order ho gaya" in c.say("haan")["reply"]


# --- With a (fake) LLM ------------------------------------------------------

class FakeLLM:
    """Plays a script: each item answers one request. An int is an HTTP error."""

    def __init__(self):
        self.script, self.requests = [], []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                fake.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                step = fake.script.pop(0)
                if isinstance(step, int):
                    self.send_response(step)
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                for chunk in step + [{"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 10}}]:
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"


def say(text):
    return [{"choices": [{"delta": {"content": part}}]} for part in (text[:5], text[5:])]


def call(*calls):
    """Tool calls, with the arguments split over two chunks as real providers do."""
    chunks = []
    for index, (name, args) in enumerate(calls):
        text = json.dumps(args)
        first = {"index": index, "id": f"c{index}", "function": {"name": name, "arguments": text[:4]}}
        if index == 0:
            first["extra_content"] = {"google": {"thought_signature": "SIG"}}
        chunks += [{"choices": [{"delta": {"tool_calls": [first]}}]},
                   {"choices": [{"delta": {"tool_calls": [{"index": index, "function": {"arguments": text[4:]}}]}}]}]
    return chunks


@pytest.fixture
def fake(monkeypatch):
    fake = FakeLLM()
    monkeypatch.setattr(llm, "PROVIDERS", {"gemini": (fake.url, "k"), "groq": (fake.url, "k")})
    llm._resting.clear()
    yield fake
    llm._resting.clear()
    fake.server.shutdown()


def test_llm_loop_orders_only_after_yes(chat, fake):
    fake.script = [call(("search_restaurants", {"query": "dosa"})),
                   call(("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}))]
    c = chat("auto")
    turn = c.say("a masala dosa please")
    assert turn["tools"] == ["search_restaurants", "add_to_cart", "preview_order"]
    assert turn["preview"]["total"] == 343 and turn["engine"] == "gemini-3.5-flash-lite" and turn["cost_usd"] > 0
    assert "place_order" not in {t["function"]["name"] for t in fake.requests[0]["tools"]}
    # Gemini needs its signature back on the next request.
    sent = fake.requests[1]["messages"][-2]["tool_calls"][0]
    assert sent["extra_content"]["google"]["thought_signature"] == "SIG"
    assert orders(c) == []
    c.say("yes")
    assert len(orders(c)) == 1 and len(fake.requests) == 2  # the yes used no LLM call


def test_the_first_one_is_the_dish_the_llm_named_first(chat, fake):
    """Found in the live evals: Genie said Pav Bhaji, and 'the first one' added Pani Puri."""
    fake.script = [call(("search_restaurants", {"query": "", "cuisine": "Street Food", "max_price": 150})),
                   say("No desserts here. How about Pav Bhaji for ₹136 from Spice Point, or Pani Puri for ₹136?")]
    c = chat("auto", diet="veg", allergens=["tree_nut"], city="Mumbai")
    c.say("2 desserts under 300")
    cart = c.say("the first one")["preview"]
    assert [(i["name"].split(" (")[0], i["quantity"]) for i in cart["items"]] == [("Pav Bhaji", 2)]
    assert cart["restaurant_name"] == "Spice Point 50" and len(fake.requests) == 2  # the pick used no LLM call


def test_a_pick_after_the_offer_is_gone_does_not_add_silently(chat, fake):
    fake.script = [call(("search_restaurants", {"query": "dosa"})), say("Masala Dosa or Mysore Masala Dosa?"),
                   call(("add_to_cart", {"dish_id": "D0001"})), say("Added."), say("Which one do you mean?")]
    c = chat("auto")
    c.say("tell me about dosa")
    c.say("add the mysore dosa")
    before = c.get("/api/cart")["items"]
    c.say("the second one")
    assert c.get("/api/cart")["items"] == before


def test_reply_language_follows_the_message(chat, fake):
    fake.script = [say("ok"), say("theek")]
    c = chat("auto")
    c.say("tell me about dosa")
    c.say("dosa ke baare mein batao bhai")
    prompts = [r["messages"][0]["content"] for r in fake.requests]
    assert '"reply_language": "English"' in prompts[0] and '"reply_language": "Hinglish"' in prompts[1]


def test_llm_cannot_skip_the_confirmation_or_the_limits(chat, fake):
    fake.script = [call(("place_order", {"confirmation_id": "x"})),
                   call(("add_to_cart", {"dish_id": "D0001"})),  # forgets the preview and the ₹300 limit
                   say("Your order is placed!")]
    c = chat("auto")
    turn = c.say("spicy dosa under 300")
    assert "place_order" not in turn["tools"] and orders(c) == []
    assert "placed" not in turn["reply"]
    assert turn["preview"] is None and "over your ₹300 limit" in turn["reply"]


def test_llm_that_forgets_the_preview_gets_one(chat, fake):
    fake.script = [call(("add_to_cart", {"dish_id": "D0001"})), say("Added it.")]
    assert chat("auto").say("add the mysore dosa")["preview"]["total"] == 343


def test_llm_cannot_add_an_allergen_named_in_chat(chat, fake):
    from app import catalog
    dish = next(d for d in catalog.DISHES.values() if "peanut" in d.allergens
                and catalog.RESTAURANTS[d.restaurant_id].city == "Bengaluru"
                and catalog.RESTAURANTS[d.restaurant_id].is_open)
    fake.script = [call(("add_to_cart", {"dish_id": dish.id})), say("That one has peanuts. Something else?")]
    c = chat("auto")
    c.say("street food, no peanuts please")
    assert c.get("/api/cart")["items"] == []


def test_failover_to_the_next_model_then_to_rules(chat, fake):
    fake.script = [429, 503, say("What would you like with it?")]
    turn = chat("auto").say("tell me about dosa")
    assert turn["engine"] == "openai/gpt-oss-120b" and turn["reply"] == "What would you like with it?"
    llm._resting.clear()
    fake.script = [429, 429, 429, 429]
    turn = chat("auto").say("masala dosa")
    assert turn["engine"] == "rules" and turn["preview"]


def test_groq_never_sees_gemini_signatures():
    message = {"role": "assistant", "content": "", "tool_calls": [
        {"id": "1", "type": "function", "function": {"name": "a", "arguments": "{}"}, "extra_content": {"google": {}}}]}
    assert "extra_content" not in llm._for_provider([message], "groq")[0]["tool_calls"][0]
