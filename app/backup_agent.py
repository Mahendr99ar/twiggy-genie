"""The backup agent: simple rules that make the same tool calls the LLM would make.

It runs only when no LLM is available (no key, or every free quota is used up), so the
live link always works. The reply shows "backup rules" as the engine, so it is never
passed off as the LLM. It understands less, but the same guardrails protect it.
"""
from . import catalog


async def run(turn, usual: list[dict]) -> None:
    p = turn.parsed
    handlers = {"set_quantity": _set_quantity, "swap": _swap, "remove": _remove, "track": _track, "cancel": _cancel,
                "cart": _cart}
    if p.action in handlers:
        await handlers[p.action](turn)
    elif p.action == "usual":
        await _usual(turn, usual)
    elif p.pick is not None and turn.state.get("options"):
        await pick(turn)
    else:
        await _order(turn)


def _find_in_cart(turn, words: str) -> dict | None:
    """The cart line that shares the most words with the text."""
    wanted = {w.rstrip("s") for w in words.lower().split()}
    scored = [(len(wanted & {w.rstrip("s") for w in i["name"].lower().split()}), i) for i in turn.cart["items"]]
    best = max(scored, key=lambda pair: pair[0], default=(0, None))
    if best[0]:
        return best[1]
    return turn.cart["items"][0] if len(turn.cart["items"]) == 1 else None


async def _add(turn, dish_id: str, quantity: int = 1, mode: str = "add") -> bool:
    result = await turn.call("add_to_cart", {"dish_id": dish_id, "quantity": quantity, "mode": mode})
    if result.get("error") == "CART_HAS_OTHER_RESTAURANT":
        turn.say(f"Your cart already has food from {turn.cart['restaurant_name']}, and one order comes from one "
                 "restaurant. Should I empty it and start again?")
    elif "error" in result:
        turn.say(result["message"])
    return "error" not in result


async def _set_quantity(turn) -> None:
    item = _find_in_cart(turn, turn.parsed.query)
    if item:
        await _add(turn, item["dish_id"], turn.parsed.quantity, "set")
    else:
        turn.say("Which dish should I change?")


async def _remove(turn) -> None:
    item = _find_in_cart(turn, turn.parsed.query)
    if item:
        await _add(turn, item["dish_id"], 0, "set")
    else:
        turn.say("Which dish should I remove?")


async def _swap(turn) -> None:
    p, old = turn.parsed, _find_in_cart(turn, turn.parsed.swap_from)
    if not old:
        turn.say("Which dish in your cart should I swap?")
        return
    menu = await turn.call("get_menu", {"restaurant_id": turn.cart["restaurant_id"], "only_safe": True})
    limit = {"less": (0, old["spice_level"] - 1), "more": (old["spice_level"] + 1, 5)}.get(
        p.relative_spice, (p.min_spice or 0, 5 if p.max_spice is None else p.max_spice))
    wanted = set(p.query.split())
    choices = [d for d in menu.get("dishes", []) if d["dish_id"] != old["dish_id"]
               and limit[0] <= d["spice_level"] <= limit[1] and wanted <= set(d["name"].lower().split())]
    if not choices:
        turn.say(f"I couldn't find a safe swap for {old['name']} at {turn.cart['restaurant_name']}. "
                 "Should I look at another restaurant?")
        return
    new = max(choices, key=lambda d: (d["rating"], -d["price"]))
    if await _add(turn, new["dish_id"], old["quantity"]):
        await _add(turn, old["dish_id"], 0, "set")
        turn.say(f"Swapped {old['name']} (spice {old['spice_level']}/5) for {new['name']} (spice "
                 f"{new['spice_level']}/5).")


async def _track(turn) -> None:
    order = await turn.call("track_order")
    turn.say(order.get("message") or
             f"Order {order['order_id']} from {order['restaurant_name']} is {order['status'].replace('_', ' ').lower()}.")


async def _cancel(turn) -> None:
    order = await turn.call("track_order")
    if "error" not in order:
        order = await turn.call("cancel_order", {"order_id": order["order_id"]})
    turn.say(order.get("message") or f"Order {order['order_id']} is cancelled.")


async def _cart(turn) -> None:
    turn.say("Your cart is empty. What would you like to eat?")  # a cart with items gets a preview in agent.py


async def _usual(turn, usual: list[dict]) -> None:
    words = set(turn.parsed.text.lower().replace("?", "").split())
    named = [u for u in usual if words & set(u["restaurant_name"].lower().split())]
    if not usual:
        turn.say("You haven't ordered with me yet, so I don't know your usual. What would you like?")
        return
    choice = (named or usual)[0]
    if await _add(turn, choice["dish_id"], turn.parsed.quantity or 1):
        turn.say(f"Your usual: {choice['name']} from {choice['restaurant_name']}.")


async def pick(turn) -> None:
    """Add the option the user chose by number. agent.py uses this too, with or without an LLM."""
    options = turn.state["options"]
    if not 1 <= turn.parsed.pick <= len(options):
        turn.say(f"I showed {len(options)} options. Which number would you like?")
        return
    await _add(turn, options[turn.parsed.pick - 1]["dish_id"],
               turn.parsed.quantity or turn.state.pop("quantity", 1))


def _list(options: list[dict]) -> str:
    return " ".join(f"{n}. {o['name']} from {o['restaurant']}, ₹{o['price']}." for n, o in enumerate(options, 1))


async def _offer(turn, reason: str, attempts: list[dict], quantity: int = 1) -> None:
    """Explain why not, and show up to 3 safe options without adding any. Tries each set of
    search filters in turn until one finds something."""
    for filters in attempts:
        await turn.call("search_restaurants", filters)
        if turn.state.get("options"):
            break
    found = turn.state.get("options", [])
    if turn.parsed.cuisine != "Desserts":  # do not offer sweets in place of a meal, unless that is all there is
        found = [o for o in found if o["cuisine"] != "Desserts"] or found
    options = turn.state["options"] = found[:3]
    turn.state["quantity"] = quantity  # so "the first one" after "10 biryanis" still means 10
    turn.say(f"{reason} " + (f"Safe options: {_list(options)} Which one would you like?" if options else
                             "I couldn't find a safe alternative either. Could you try another dish or cuisine?"))


async def _order(turn) -> None:
    p = turn.parsed
    quantity = p.quantity or 1
    limit = turn.state.get("max_total")
    filters = {"query": p.query, "cuisine": p.cuisine, "max_eta_minutes": p.max_eta, "min_spice": p.min_spice,
               "max_spice": p.max_spice, "max_price": limit // quantity if limit else None,
               "sort_by": "eta" if p.fast else "price" if p.cheap else "best"}
    # Fallbacks from closest to loosest: one word of the dish, then anything within the price.
    price_only = {"max_price": filters["max_price"]}
    similar = [{**price_only, "query": w} for w in reversed(p.query.split())
               if w not in ("egg", "prawn", "chicken", "mutton", "fish", "crab")]

    if p.unknown_words and not p.query and not p.cuisine and not p.restaurant_name:
        await _offer(turn, f"I couldn't find {' '.join(p.unknown_words)} on Twiggy.", [filters, price_only], quantity)
        return

    if p.restaurant_name:
        exists = any(r.name.lower() == p.restaurant_name.lower() and r.city == turn.user.city
                     for r in catalog.RESTAURANTS.values())
        if not exists:
            await _offer(turn, f"I couldn't find {p.restaurant_name} in {turn.user.city}.", [filters, price_only],
                         quantity)
            return
        filters["query"] = f"{p.restaurant_name} {p.query}"

    result = await turn.call("search_restaurants", filters)
    if "error" in result:
        turn.say(result["message"])
        return
    if not result["total_matches"]:
        if not result["on_menus"]:
            reason = result["note"]
        elif result["hidden_unsafe_matches"]:
            why = result["note"].split(": ", 1)[-1].split(").")[0].split(";")[0]
            reason = f"The {p.query or p.cuisine or 'food'} here {why}, so I won't add it."
        else:
            reason = "Nothing matches all of that."
            similar.insert(0, {**price_only, "query": filters["query"], "cuisine": p.cuisine})
        await _offer(turn, reason, [*similar, price_only], quantity)
        return

    # A lunch or dinner request should not end up as only a dessert.
    restaurants = [r for r in result["restaurants"] if p.cuisine or p.query or r["cuisine"] != "Desserts"]
    dishes = [(r, d) for r in restaurants or result["restaurants"] for d in r["dishes"]]
    affordable = [(r, d) for r, d in dishes if d["price"] * quantity <= turn.user.budget]
    restaurant, dish = (affordable or dishes)[0]
    if await _add(turn, dish["dish_id"], quantity):
        turn.say(f"I picked {dish['name']} from {restaurant['name']}: spice {dish['spice_level']}/5, rated "
                 f"{dish['rating']}, about {dish['eta_minutes']} minutes.")
