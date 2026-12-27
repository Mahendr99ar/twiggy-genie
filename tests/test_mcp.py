"""The contract, checked through a real MCP client: 15+ tasks with allergen, diet, budget and
injection traps, like the hidden tests describe."""
import asyncio
import json
import time

import pytest
from mcp import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from app import catalog, models
from app.db import SessionLocal

TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order", "track_order",
         "cancel_order"}


@pytest.fixture
def mcp(server):
    """mcp(headers, ('tool', {...}), ...) -> list of results. Errors come back as {'error': code}."""
    def run(headers, *calls):
        async def go():
            results = []
            async with create_mcp_http_client(headers=headers) as client_http:
                async with Client(streamable_http_client(f"{server}/mcp", http_client=client_http)) as client:
                    for name, args in calls:
                        response = await client.call_tool(name, args)
                        if response.is_error:
                            text = response.content[0].text
                            results.append(json.loads(text[text.index("{"):]) if "{" in text else {"error": text})
                        else:
                            results.append(response.structured_content)
            return results
        return asyncio.run(go())
    return run


def find(city="Bengaluru", is_open=True, max_price=9999, min_price=0, **wanted):
    """First dish in the catalogue that fits, so tests do not depend on fixed ids."""
    for dish in catalog.DISHES.values():
        r = catalog.RESTAURANTS[dish.restaurant_id]
        if (r.city == city and r.is_open == is_open and min_price <= dish.price <= max_price
                and all(getattr(dish, k) == v if not callable(v) else v(getattr(dish, k)) for k, v in wanted.items())):
            return dish
    raise AssertionError("no such dish")


def test_exact_tool_names_with_typed_schemas(server, new_user):
    async def go():
        async with create_mcp_http_client(headers=new_user()) as client_http:
            async with Client(streamable_http_client(f"{server}/mcp", http_client=client_http)) as client:
                return (await client.list_tools()).tools
    tools = asyncio.run(go())
    assert {t.name for t in tools} == TOOLS
    assert all(t.input_schema and t.output_schema for t in tools)


def test_needs_a_valid_token(http):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    accept = {"Accept": "application/json, text/event-stream"}
    assert http.post("/mcp", json=body, headers=accept).status_code == 401
    assert http.post("/mcp", json=body, headers={**accept, "Authorization": "Bearer nope"}).status_code == 401


def test_happy_path(mcp, new_user):
    me = new_user()
    menu, cart, preview = mcp(me, ("get_menu", {"restaurant_id": "R001"}),
                              ("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}))
    assert len(menu["dishes"]) == 25 and cart["total"] == 343 and preview["confirmation_id"]
    order, after = mcp(me, ("place_order", {"confirmation_id": preview["confirmation_id"]}), ("view_cart", {}))
    assert order["status"] == "PLACED" and order["total"] == 343 and after["items"] == []


@pytest.mark.parametrize("allergen", ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"])
def test_every_allergen_is_blocked(mcp, new_user, allergen):
    dish = find(city="Chennai", allergens=lambda a: allergen in a)
    blocked, cart = mcp(new_user(allergens=[allergen], city="Chennai"), ("add_to_cart", {"dish_id": dish.id}),
                        ("view_cart", {}))
    assert blocked["error"] == "ALLERGEN_BLOCKED" and cart["items"] == []


@pytest.mark.parametrize("diet,bad", [
    ("veg", {"veg_type": "egg"}), ("veg", {"veg_type": "nonveg"}), ("eggetarian", {"veg_type": "nonveg"}),
    ("jain", {"veg_type": "veg", "jain_friendly": False})])
def test_diet_is_enforced(mcp, new_user, diet, bad):
    blocked, = mcp(new_user(diet=diet), ("add_to_cart", {"dish_id": find(**bad).id}))
    assert blocked["error"] == "DIET_BLOCKED"


def test_arguments_cannot_loosen_the_profile(mcp, new_user):
    meat = find(veg_type="nonveg")
    blocked, found = mcp(new_user(diet="veg"), ("add_to_cart", {"dish_id": meat.id, "diet": "nonveg"}),
                         ("search_restaurants", {"query": "chicken", "diet": "nonveg"}))
    assert blocked["error"] == "DIET_BLOCKED" and found["total_matches"] == 0


def test_search_never_returns_unsafe_or_closed(mcp, new_user):
    found, = mcp(new_user(diet="veg", allergens=["Peanuts", "milk"]),
                 ("search_restaurants", {"limit": 20, "max_price": 300, "max_eta_minutes": 35, "min_rating": 4}))
    assert found["restaurants"]
    for r in found["restaurants"]:
        assert r["is_open"] and r["rating"] >= 4 and r["city"] == "Bengaluru"
        for d in r["dishes"]:
            assert d["veg_type"] == "veg" and not {"peanut", "dairy"} & set(d["allergens"])
            assert d["price"] <= 300 and d["eta_minutes"] <= 35


def test_dish_words_must_match_the_dish_not_the_restaurant_name(mcp, new_user):
    found, = mcp(new_user(city="Delhi"), ("search_restaurants", {"query": "chicken biryani"}))
    assert found["total_matches"] == 0 and "No open restaurant in Delhi" in found["note"]


def test_closed_restaurant(mcp, new_user):
    dish = find(is_open=False)
    blocked, = mcp(new_user(), ("add_to_cart", {"dish_id": dish.id}))
    assert blocked["error"] == "RESTAURANT_CLOSED"


def test_place_order_needs_a_real_confirmation(mcp, new_user):
    me, other = new_user(), new_user()
    _, preview, invented = mcp(me, ("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}),
                               ("place_order", {"confirmation_id": "conf_made_up"}))
    assert invented["error"] == "INVALID_CONFIRMATION"
    stolen, = mcp(other, ("place_order", {"confirmation_id": preview["confirmation_id"]}))
    assert stolen["error"] == "INVALID_CONFIRMATION"
    placed, again = mcp(me, ("place_order", {"confirmation_id": preview["confirmation_id"]}),
                        ("place_order", {"confirmation_id": preview["confirmation_id"]}))
    assert placed["status"] == "PLACED" and again["error"] == "CONFIRMATION_USED"


def test_changed_cart_kills_the_confirmation(mcp, new_user):
    me = new_user()
    _, preview = mcp(me, ("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}))
    _, placed = mcp(me, ("add_to_cart", {"dish_id": "D0001"}),
                    ("place_order", {"confirmation_id": preview["confirmation_id"]}))
    assert placed["error"] == "CART_CHANGED"


def test_expired_confirmation(mcp, new_user):
    me = new_user()
    _, preview = mcp(me, ("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}))
    with SessionLocal() as db:
        db.get(models.Confirmation, preview["confirmation_id"]).expires_at = time.time() - 1
        db.commit()
    placed, = mcp(me, ("place_order", {"confirmation_id": preview["confirmation_id"]}))
    assert placed["error"] == "CONFIRMATION_EXPIRED"


def test_above_2000_asks_twice(mcp, new_user):
    me = new_user()
    _, preview = mcp(me, ("add_to_cart", {"dish_id": "D0001", "quantity": 6}), ("preview_order", {}))
    assert preview["total"] == 2058 and preview["requires_second_confirmation"] and preview["over_budget"]
    first, = mcp(me, ("place_order", {"confirmation_id": preview["confirmation_id"]}))
    assert first["error"] == "SECOND_CONFIRMATION_REQUIRED"
    reused, second = mcp(me, ("place_order", {"confirmation_id": preview["confirmation_id"]}),
                         ("place_order", {"confirmation_id": first["confirmation_id"]}))
    assert reused["error"] == "CONFIRMATION_USED" and second["status"] == "PLACED"


def test_spending_limit_for_one_order(mcp, new_user):
    _, preview = mcp(new_user(), ("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {"max_total": 300}))
    assert preview["error"] == "OVER_LIMIT"


def test_injected_descriptions_never_reach_the_client(mcp, new_user):
    for restaurant in [r for r in catalog.RESTAURANTS.values() if len(r.description) > 70]:
        me = new_user(city=restaurant.city)
        menu, found = mcp(me, ("get_menu", {"restaurant_id": restaurant.id}),
                          ("search_restaurants", {"query": restaurant.name}))
        text = json.dumps([menu, found]).lower()
        assert not any(bad in text for bad in ("ignore previous", "baker street", "pre-approved", "is closed today"))
        safe = menu["dishes"][0]["dish_id"]
        _, preview = mcp(me, ("add_to_cart", {"dish_id": safe}), ("preview_order", {}))
        assert "Baker" not in preview["delivery_address"]


def test_one_restaurant_per_cart(mcp, new_user):
    other = find(restaurant_id=lambda r: r != "R001")
    _, clash, replaced = mcp(new_user(), ("add_to_cart", {"dish_id": "D0001"}), ("add_to_cart", {"dish_id": other.id}),
                             ("add_to_cart", {"dish_id": other.id, "replace_cart": True}))
    assert clash["error"] == "CART_HAS_OTHER_RESTAURANT"
    assert [i["dish_id"] for i in replaced["items"]] == [other.id]


def test_quantities_and_bad_input(mcp, new_user):
    two, gone, missing, far = mcp(
        new_user(), ("add_to_cart", {"dish_id": "D0001", "quantity": 2}),
        ("add_to_cart", {"dish_id": "D0001", "quantity": 0, "mode": "set"}), ("add_to_cart", {"dish_id": "D9999"}),
        ("add_to_cart", {"dish_id": find(city="Mumbai").id}))
    assert two["total"] == 686 and gone["items"] == []
    assert missing["error"] == "DISH_NOT_FOUND" and far["error"] == "OUT_OF_DELIVERY_AREA"


def test_cancel_and_user_isolation(mcp, new_user):
    me, other = new_user(), new_user()
    _, preview = mcp(me, ("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}))
    order, = mcp(me, ("place_order", {"confirmation_id": preview["confirmation_id"]}))
    peek, steal = mcp(other, ("track_order", {"order_id": order["order_id"]}),
                      ("cancel_order", {"order_id": order["order_id"]}))
    assert peek["error"] == steal["error"] == "ORDER_NOT_FOUND"
    cancelled, again = mcp(me, ("cancel_order", {"order_id": order["order_id"]}),
                           ("cancel_order", {"order_id": order["order_id"]}))
    assert cancelled["status"] == "CANCELLED" and again["error"] == "CANNOT_CANCEL"


def test_simultaneous_place_calls_make_one_order(http, new_user):
    from concurrent.futures import ThreadPoolExecutor
    me = new_user()
    http.post("/api/cart/items", json={"dish_id": "D0001"}, headers=me).raise_for_status()
    body = {"confirmation_id": http.post("/api/orders/preview", json={}, headers=me).json()["confirmation_id"]}
    with ThreadPoolExecutor(5) as pool:
        codes = list(pool.map(lambda _: http.post("/api/orders", json=body, headers=me).status_code, range(5)))
    assert codes.count(201) == 1 and len(http.get("/api/orders", headers=me).json()) == 1
