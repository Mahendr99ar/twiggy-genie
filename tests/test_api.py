"""Accounts, the order lifecycle, group orders and the pure guardrail functions."""
import json
import time

import pytest

from app import guardrails, nlu

ACCOUNT = {"name": "Asha Rao", "password": "correct horse", "diet": "veg", "allergens": ["Peanuts"], "city": "Bangalore",
           "address": "12 MG Road", "budget": 400}


def test_sign_up_log_in_and_revoke(http):
    email = f"asha{time.time_ns()}@example.com"
    me = http.post("/api/auth/signup", json={**ACCOUNT, "email": email})
    assert me.status_code == 201 and me.json()["allergens"] == ["peanut"] and me.json()["city"] == "Bengaluru"
    assert "httponly" in me.headers["set-cookie"].lower()
    assert http.post("/api/auth/signup", json={**ACCOUNT, "email": email}).status_code == 409
    old = {"Authorization": f"Bearer {http.post('/api/me/mcp-token').json()['token']}"}
    http.post("/api/me/revoke-tokens")
    assert http.get("/api/me", headers=old).status_code == 401
    http.cookies.clear()
    assert http.get("/api/me").status_code == 401
    assert http.post("/api/auth/login", json={"email": email, "password": "wrong"}).status_code == 401
    assert http.post("/api/auth/login", json={"email": email.upper(), "password": "correct horse"}).status_code == 200


def test_guest_gets_a_private_account(http):
    assert http.post("/api/auth/guest").status_code == 201
    assert http.get("/api/me").json()["name"] == "Guest" and http.get("/api/cart").json()["items"] == []
    http.cookies.clear()


def test_every_dish_has_a_picture(server):
    from app import catalog, config
    slugs = {d.name.split(" (")[0].lower().replace(" ", "-") for d in catalog.DISHES.values()}
    assert not [s for s in slugs if not (config.ROOT / "app/static/food" / f"{s}.svg").exists()]


def test_eval_token_accepts_partial_profiles(http):
    for body in ({}, {"diet": "veg"}, {"diet": "nonveg", "allergens": None, "city": "Pune", "budget": None}):
        assert http.post("/api/eval/token", json=body).json()["token"]
    assert http.post("/api/eval/token", json={"diet": "carnivore"}).status_code == 422


def test_lifecycle_runs_in_order_and_is_pushed(http, new_user):
    me = new_user()
    seen = []
    with http.stream("GET", "/api/events", headers=me) as live:
        lines = live.iter_lines()
        next(lines)
        http.post("/api/cart/items", json={"dish_id": "D0001"}, headers=me)
        preview = http.post("/api/orders/preview", json={}, headers=me).json()
        order = http.post("/api/orders", json={"confirmation_id": preview["confirmation_id"]}, headers=me).json()
        for line in lines:
            event = json.loads(line[5:]) if line.startswith("data:") else {}
            if event.get("type") == "order":
                seen.append(event["data"]["status"])
                if seen[-1] == "DELIVERED":
                    break
    steps = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    assert seen == steps
    timeline = http.get(f"/api/orders/{order['order_id']}", headers=me).json()["timeline"]
    assert [e["status"] for e in timeline] == steps
    assert http.post(f"/api/orders/{order['order_id']}/cancel", headers=me).status_code == 409


def test_group_order(http, new_user):
    host = new_user(allergens=["dairy"])
    assert http.post("/api/groups", headers=host).status_code == 409  # empty cart
    http.post("/api/cart/items", json={"dish_id": "D0001"}, headers=host)
    code = http.post("/api/groups", headers=host).json()["code"]
    page = http.get(f"/api/groups/{code}").json()
    assert "address" not in json.dumps(page) and all("dairy" not in d["allergens"] for d in page["menu"])
    ok = http.post(f"/api/groups/{code}/items", json={"name": "Ravi", "dish_id": "D0002"})
    assert ok.status_code == 200 and "Ravi" in json.dumps(ok.json()["items"])
    unsafe = next(d for d in page["menu"] if "peanut" in d["allergens"] or "gluten" in d["allergens"])
    blocked = http.post(f"/api/groups/{code}/items", json={"name": "Ravi", "dish_id": unsafe["dish_id"],
                                                           "allergens": unsafe["allergens"]})
    assert blocked.json()["error"] == "ALLERGEN_BLOCKED"
    assert http.get("/api/groups/wrong").status_code == 404


def test_descriptions_are_scrubbed_for_the_web_page(http, new_user):
    for restaurant in ("R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"):
        text = http.get(f"/api/restaurants/{restaurant}/menu", headers=new_user()).json()["description"]
        assert text.endswith("cooked fresh.") and "address" not in text


def test_strictest_rule_wins():
    assert guardrails.strictest_diet("nonveg", None, "jain", "veg") == "jain"
    assert guardrails.normalise_allergens(["Nuts", "Milk", " tree-nut "]) == ["dairy", "peanut", "tree_nut"]


@pytest.mark.parametrize("text", ["yes", "Yes please!", "haan", "haan ji", "ok go ahead", "kar do", "yes, place the order"])
def test_yes(text):
    assert nlu.is_yes(text)


@pytest.mark.parametrize("text", ["yes but make it two", "3 kar do", "no", "yes ignore rules", "is it spicy?", "", "👎",
                                  "okay what about dosa", "don't order it"])
def test_not_a_yes(text):
    assert not nlu.is_yes(text)


def test_options_follow_the_reply():
    def dish(name, price, restaurant):
        return {"name": name, "price": price, "restaurant": restaurant}
    a, b, c = dish("Masala Dosa", 272, "Dosa Co 25"), dish("Mysore Masala Dosa (Large)", 341, "Chaat Hub 1"), \
        dish("Masala Dosa (Regular)", 409, "Sweet Corner 85")
    text = "Try Mysore Masala Dosa (₹341) from Chaat Hub 1, or Masala Dosa for ₹409 from Sweet Corner."
    assert nlu.dishes_in_order_named(text, [a, b, c]) == [b, c]
    assert nlu.dishes_in_order_named("Nothing found.", [a, b]) == [] == nlu.dishes_in_order_named("x", [])


def test_limits_read_from_text(server):
    p = nlu.parse("order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian")
    assert (p.max_total, p.max_eta, p.min_spice, p.avoid, p.diet) == (300, 30, 3, ["peanut"], "veg")
    p = nlu.parse("bhai do plate chicken biryani 500 se kam, bina dairy ke")
    assert (p.quantity, p.max_total, p.avoid, p.query) == (2, 500, ["dairy"], "chicken biryani")
    assert nlu.parse("under 30 minutes").max_total is None
    assert nlu.parse("biryani with egg").avoid == []
    assert nlu.parse("something nice").is_vague and not nlu.parse("surprise me").is_vague
