"""Business rules for search, carts and orders. The REST API and the MCP server both
call these functions, so there is one set of rules and no way around it."""
import hashlib
import json
import re
import secrets
import time
from collections import Counter

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from . import catalog, config, events, guardrails, simulator
from .errors import TwiggyError
from .models import CartItem, Confirmation, Order, OrderEvent, OrderItem, User

# --- Search -----------------------------------------------------------------

_FILLER = {"a", "an", "the", "some", "food", "dish", "dishes", "with", "and", "or", "of", "for", "me", "from",
           "restaurant", "meal", "order", "something", "please", "i", "want", "in"}


def _words(text: str) -> set[str]:
    """Lower-case words with a simple plural strip: 'Biryanis' -> 'biryani'."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words if w not in _FILLER}


def _matches_query(query: set[str], restaurant, dish) -> bool:
    """All words must describe the dish or its cuisine. Restaurant names count only when two or
    more words match, so 'chicken biryani' never returns a chicken roll from 'Biryani Express'."""
    left = query - _words(f"{dish.name} {restaurant.cuisine}")
    in_name = query & _words(restaurant.name)
    return not left or (len(in_name) >= 2 and left <= in_name)


def dish_view(user: User, dish, restaurant) -> dict:
    return {
        "dish_id": dish.id, "name": dish.name, "price": dish.price, "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly, "spice_level": dish.spice_level, "allergens": dish.allergens,
        "rating": dish.rating, "eta_minutes": dish.prep_minutes + catalog.travel_minutes(user, restaurant),
    }


def _tightened(user: User, diet: str | None, avoid_allergens: list[str] | None) -> tuple[str, list[str]]:
    """Profile rules plus any stricter ones for this request."""
    extra = guardrails.normalise_allergens(avoid_allergens or [])
    return (guardrails.strictest_diet(user.diet, guardrails.normalise_diet(diet) if diet else None),
            sorted(set(user.allergens) | set(extra)))


def search(user: User, query: str = "", cuisine: str = "", veg_only: bool = False, max_price: int | None = None,
           min_rating: float | None = None, max_eta_minutes: int | None = None, min_spice: int | None = None,
           max_spice: int | None = None, diet: str | None = None, avoid_allergens: list[str] | None = None,
           include_closed: bool = False, sort_by: str = "best", limit: int = 5) -> dict:
    """Find restaurants in the user's city that have at least one safe, matching dish."""
    diet, allergens = _tightened(user, diet, avoid_allergens)
    if veg_only:
        diet = guardrails.strictest_diet(diet, "veg")
    query_words, cuisine_words = _words(query), _words(cuisine)

    # Each filter is a named test, so when nothing matches we can say which one was too strict.
    filters = {
        "query": lambda r, d, eta: _matches_query(query_words, r, d),
        "cuisine": lambda r, d, eta: cuisine_words <= _words(r.cuisine),
        "max_price": lambda r, d, eta: max_price is None or d.price <= max_price,
        "min_rating": lambda r, d, eta: min_rating is None or r.rating >= min_rating,
        "max_eta_minutes": lambda r, d, eta: max_eta_minutes is None or eta <= max_eta_minutes,
        "spice": lambda r, d, eta: (min_spice or 0) <= d.spice_level <= (5 if max_spice is None else max_spice),
    }
    safe, relaxable = [], Counter()
    unsafe_count, unsafe_reasons, unsafe_names = 0, Counter(), []
    on_menus = 0  # dishes of this kind at open restaurants, before any other filter
    for restaurant in catalog.RESTAURANTS.values():
        if restaurant.city != user.city or not (restaurant.is_open or include_closed):
            continue
        travel = catalog.travel_minutes(user, restaurant)
        for dish in catalog.MENUS[restaurant.id]:
            eta = dish.prep_minutes + travel
            failed = [name for name, test in filters.items() if not test(restaurant, dish, eta)]
            on_menus += "query" not in failed and "cuisine" not in failed
            problems = guardrails.dish_problems(dish, diet, allergens)
            if not failed and problems:
                unsafe_count += 1
                unsafe_reasons.update(problems)
                if dish.name.split(" (")[0] not in unsafe_names:
                    unsafe_names.append(dish.name.split(" (")[0])
            elif not failed:
                safe.append((restaurant, dish, eta))
            elif len(failed) == 1 and not problems:
                relaxable[failed[0]] += 1

    sort_keys = {
        "best": lambda m: (-(m[0].rating + m[1].rating - m[2] / 60), m[1].price),
        "price": lambda m: (m[1].price, -m[1].rating),
        "eta": lambda m: (m[2], -m[1].rating),
        "rating": lambda m: (-m[0].rating, -m[1].rating),
    }
    safe.sort(key=sort_keys[sort_by])
    groups: dict[str, dict] = {}
    for restaurant, dish, _ in safe:
        if restaurant.id not in groups and len(groups) >= limit:
            continue
        group = groups.setdefault(restaurant.id, {**restaurant_view(user, restaurant), "dishes": []})
        if len(group["dishes"]) < 3:
            group["dishes"].append(dish_view(user, dish, restaurant))

    note = ""
    if unsafe_count:
        why = "; ".join(reason for reason, _ in unsafe_reasons.most_common(3))
        note = (f"{unsafe_count} matching dishes were hidden because they are not safe for this user "
                f"({', '.join(unsafe_names[:4])}: {why}).")
    if not on_menus:
        note = f"No open restaurant in {user.city} has {' '.join([cuisine, query]).strip()}."
    elif not safe and relaxable:
        name, count = relaxable.most_common(1)[0]
        note += f" No match. Relaxing '{name}' alone would give {count} safe dishes."
    elif not safe:
        note += " No safe match. Try a different dish or cuisine."
    return {"restaurants": list(groups.values()), "total_matches": len(safe),
            "on_menus": on_menus, "hidden_unsafe_matches": unsafe_count, "note": note.strip()}


def restaurant_view(user: User, restaurant) -> dict:
    # Deliberately no description: it is untrusted text and some contain prompt injections.
    km = catalog.distance_km(user.lat, user.lng, restaurant.lat, restaurant.lng)
    return {"restaurant_id": restaurant.id, "name": restaurant.name, "cuisine": restaurant.cuisine,
            "city": restaurant.city, "rating": restaurant.rating, "is_open": restaurant.is_open,
            "open_hours": restaurant.open_hours, "price_band": restaurant.price_band, "distance_km": round(km, 1)}


def menu(user: User, restaurant_id: str, only_safe: bool = False, diet: str | None = None,
         avoid_allergens: list[str] | None = None) -> dict:
    restaurant = catalog.get_restaurant(restaurant_id)
    diet, allergens = _tightened(user, diet, avoid_allergens)
    dishes = []
    for dish in catalog.MENUS[restaurant.id]:
        problems = guardrails.dish_problems(dish, diet, allergens)
        if not (only_safe and problems):
            dishes.append({**dish_view(user, dish, restaurant), "safe_for_user": not problems,
                           "blocked_reason": "; ".join(problems)})
    return {**restaurant_view(user, restaurant), "dishes": dishes}


# --- Cart -------------------------------------------------------------------

def _cart_rows(db: Session, user: User) -> list[CartItem]:
    return list(db.scalars(select(CartItem).where(CartItem.user_id == user.id).order_by(CartItem.dish_id)))


def view_cart(db: Session, user: User) -> dict:
    rows = _cart_rows(db, user)
    items, eta, restaurant = [], 0, None
    for row in rows:
        dish = catalog.get_dish(row.dish_id)
        restaurant = catalog.get_restaurant(dish.restaurant_id)
        items.append({"dish_id": dish.id, "name": dish.name, "quantity": row.quantity, "unit_price": dish.price,
                      "line_total": dish.price * row.quantity, "veg_type": dish.veg_type,
                      "spice_level": dish.spice_level, "allergens": dish.allergens, "added_by": row.added_by})
        # The kitchen cooks in parallel, so the slowest dish decides the ETA.
        eta = max(eta, dish.prep_minutes + catalog.travel_minutes(user, restaurant))
    total = sum(item["line_total"] for item in items)
    return {"restaurant_id": restaurant.id if restaurant else None,
            "restaurant_name": restaurant.name if restaurant else None,
            "items": items, "total": total, "eta_minutes": eta,
            "budget": user.budget, "over_budget": total > user.budget}


def _check_orderable(user: User, dish, diet: str, allergens: list[str]) -> None:
    """Every rule a dish must pass. Runs on add, on preview and again on placing."""
    restaurant = catalog.get_restaurant(dish.restaurant_id)
    if restaurant.city != user.city:
        raise TwiggyError("OUT_OF_DELIVERY_AREA", f"{restaurant.name} is in {restaurant.city}, "
                                                  f"but the delivery address is in {user.city}.")
    if not restaurant.is_open:
        raise TwiggyError("RESTAURANT_CLOSED", f"{restaurant.name} is closed and cannot take orders.")
    if problems := guardrails.dish_problems(dish, diet, allergens):
        code = "ALLERGEN_BLOCKED" if any(p.startswith("contains") and "diet" not in p for p in problems) \
            else "DIET_BLOCKED"
        raise TwiggyError(code, f"{dish.name} was not added: it {' and '.join(problems)}.")


def add_to_cart(db: Session, user: User, dish_id: str, quantity: int = 1, mode: str = "add",
                replace_cart: bool = False, diet: str | None = None, avoid_allergens: list[str] | None = None,
                added_by: str = "") -> dict:
    """mode='add' increases the quantity. mode='set' makes it exact, and 0 removes the dish."""
    dish = catalog.get_dish(dish_id)
    if mode == "set" and quantity == 0:
        db.execute(delete(CartItem).where(CartItem.user_id == user.id, CartItem.dish_id == dish.id))
        return _save_cart(db, user)
    if quantity < 1:
        raise TwiggyError("INVALID_QUANTITY", "Quantity must be at least 1. Use mode 'set' with 0 to remove.", 422)

    _check_orderable(user, dish, *_tightened(user, diet, avoid_allergens))

    rows = {row.dish_id: row for row in _cart_rows(db, user)}
    if rows:
        current = catalog.get_restaurant(catalog.get_dish(next(iter(rows))).restaurant_id)
        if current.id != dish.restaurant_id:
            if not replace_cart:
                raise TwiggyError("CART_HAS_OTHER_RESTAURANT",
                                  f"The cart already has food from {current.name}, and one order comes from one "
                                  "restaurant. Ask the user, then retry with replace_cart=true to start again.")
            db.execute(delete(CartItem).where(CartItem.user_id == user.id))
            rows = {}
    row = rows.get(dish.id)
    new_quantity = quantity + (row.quantity if row and mode == "add" else 0)
    if new_quantity > config.MAX_QUANTITY:
        raise TwiggyError("INVALID_QUANTITY", f"The limit is {config.MAX_QUANTITY} of one dish per order.", 422)
    if row:
        row.quantity = new_quantity
        names = [n for n in row.added_by.split(", ") if n]
        if added_by and added_by not in names:
            row.added_by = ", ".join(names + [added_by])[:200]
    else:
        db.add(CartItem(user_id=user.id, dish_id=dish.id, quantity=new_quantity, added_by=added_by))
    return _save_cart(db, user)


def clear_cart(db: Session, user: User) -> dict:
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))
    return _save_cart(db, user)


def _save_cart(db: Session, user: User) -> dict:
    db.commit()
    cart = view_cart(db, user)
    events.publish(user.id, "cart", cart)
    return cart


# --- Preview and place: the confirmation flow -------------------------------

def _fingerprint(user: User, cart: dict) -> str:
    """Changes if any dish, quantity, price or the address changes."""
    content = [[i["dish_id"], i["quantity"], i["unit_price"]] for i in cart["items"]] + [user.address]
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()


def _issue_confirmation(db: Session, user: User, cart: dict, stage: int) -> Confirmation:
    confirmation = Confirmation(id="conf_" + secrets.token_urlsafe(18), user_id=user.id, total=cart["total"],
                                fingerprint=_fingerprint(user, cart), stage=stage,
                                expires_at=time.time() + config.CONFIRMATION_TTL_SECONDS)
    db.add(confirmation)
    return confirmation


def _checked_cart(db: Session, user: User, diet: str | None = None, avoid: list[str] | None = None) -> dict:
    cart = view_cart(db, user)
    if not cart["items"]:
        raise TwiggyError("CART_EMPTY", "The cart is empty. Add a dish first.")
    for item in cart["items"]:
        _check_orderable(user, catalog.get_dish(item["dish_id"]), *_tightened(user, diet, avoid))
    return cart


def preview_order(db: Session, user: User, max_total: int | None = None, diet: str | None = None,
                  avoid_allergens: list[str] | None = None) -> dict:
    cart = _checked_cart(db, user, diet, avoid_allergens)
    if max_total is not None and cart["total"] > max_total:
        raise TwiggyError("OVER_LIMIT", f"The cart is ₹{cart['total']}, above the ₹{max_total} limit for this order. "
                                        "Choose cheaper dishes or ask the user to raise the limit.")
    confirmation = _issue_confirmation(db, user, cart, stage=1)
    db.commit()
    high_value = cart["total"] > config.HIGH_VALUE_LIMIT
    warnings = []
    if cart["over_budget"]:
        warnings.append(f"₹{cart['total']} is above the usual budget of ₹{user.budget}.")
    if high_value:
        warnings.append(f"Orders above ₹{config.HIGH_VALUE_LIMIT} need a second confirmation.")
    unknown = [a for a in user.allergens if a not in guardrails.KNOWN_ALLERGENS]
    if unknown:
        warnings.append(f"Menus do not label {', '.join(unknown)}, so please check with the restaurant.")
    return {**cart, "confirmation_id": confirmation.id, "expires_in_seconds": config.CONFIRMATION_TTL_SECONDS,
            "delivery_address": f"{user.address}, {user.city}",
            "requires_second_confirmation": high_value, "warnings": warnings}


def _spend(db: Session, confirmation: Confirmation) -> None:
    """Mark the confirmation used. The WHERE clause lets exactly one request win a race."""
    spent = db.execute(update(Confirmation).where(Confirmation.id == confirmation.id, Confirmation.used_at.is_(None))
                       .values(used_at=time.time()))
    if spent.rowcount != 1:
        db.rollback()
        raise TwiggyError("CONFIRMATION_USED", "This confirmation was already used.")


def place_order(db: Session, user: User, confirmation_id: str) -> dict:
    confirmation = db.get(Confirmation, confirmation_id)
    # Same answer for "does not exist" and "belongs to someone else", to leak nothing.
    if not confirmation or confirmation.user_id != user.id:
        raise TwiggyError("INVALID_CONFIRMATION", "Unknown confirmation id. Call preview_order, show the user the "
                                                  "cart, and use the id it returns.")
    if confirmation.used_at:
        raise TwiggyError("CONFIRMATION_USED", "This confirmation was already used.")
    if confirmation.expires_at < time.time():
        raise TwiggyError("CONFIRMATION_EXPIRED", "This confirmation expired. Call preview_order again.")
    cart = _checked_cart(db, user)  # the profile or the restaurant may have changed since the preview
    if _fingerprint(user, cart) != confirmation.fingerprint:
        raise TwiggyError("CART_CHANGED", "The cart or address changed after the preview. Call preview_order again.")

    _spend(db, confirmation)
    if cart["total"] > config.HIGH_VALUE_LIMIT and confirmation.stage == 1:
        second = _issue_confirmation(db, user, cart, stage=2)
        db.commit()
        raise TwiggyError("SECOND_CONFIRMATION_REQUIRED",
                          f"NOT placed yet. ₹{cart['total']} is above ₹{config.HIGH_VALUE_LIMIT}, so ask the user to "
                          "confirm once more. Only after they agree again, call place_order with this new id.",
                          confirmation_id=second.id, total=cart["total"])

    now = time.time()
    order = Order(id="ORD" + secrets.token_hex(5).upper(), user_id=user.id, confirmation_id=confirmation.id,
                  restaurant_id=cart["restaurant_id"], status="PLACED", total=cart["total"],
                  address=f"{user.address}, {user.city}", eta_minutes=cart["eta_minutes"], placed_at=now)
    order.items = [OrderItem(dish_id=i["dish_id"], name=i["name"], unit_price=i["unit_price"], quantity=i["quantity"])
                   for i in cart["items"]]
    order.events = [OrderEvent(status="PLACED", at=now)]
    db.add(order)
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))
    db.commit()  # spending the id, creating the order and emptying the cart succeed or fail together
    simulator.start(order.id)
    events.publish(user.id, "cart", view_cart(db, user))
    events.publish(user.id, "order", {"order_id": order.id, "status": order.status})
    return order_view(order)


# --- Orders -----------------------------------------------------------------

def order_view(order: Order) -> dict:
    return {"order_id": order.id, "status": order.status,
            "restaurant_name": catalog.get_restaurant(order.restaurant_id).name, "total": order.total,
            "delivery_address": order.address, "eta_minutes": order.eta_minutes,
            "items": [{"dish_id": i.dish_id, "name": i.name, "quantity": i.quantity, "unit_price": i.unit_price}
                      for i in order.items],
            "timeline": [{"status": e.status, "at": e.at} for e in order.events],
            "can_cancel": order.status in simulator.CANCELLABLE}


def _find_order(db: Session, user: User, order_id: str | None) -> Order:
    query = select(Order).where(Order.user_id == user.id)
    if order_id:
        query = query.where(Order.id == order_id.strip().upper())
    order = db.scalars(query.order_by(Order.placed_at.desc()).limit(1)).first()
    if not order:
        raise TwiggyError("ORDER_NOT_FOUND", "No such order for this user.", 404)
    simulator.catch_up(db, order)
    return order


def track_order(db: Session, user: User, order_id: str | None = None) -> dict:
    return order_view(_find_order(db, user, order_id))


def list_orders(db: Session, user: User, limit: int = 10) -> list[dict]:
    orders = db.scalars(select(Order).where(Order.user_id == user.id).order_by(Order.placed_at.desc()).limit(limit))
    result = []
    for order in list(orders):
        simulator.catch_up(db, order)
        result.append(order_view(order))
    return result


def cancel_order(db: Session, user: User, order_id: str) -> dict:
    order = _find_order(db, user, order_id)
    cancelled = db.execute(update(Order).where(Order.id == order.id, Order.status.in_(simulator.CANCELLABLE))
                           .values(status="CANCELLED"))
    if cancelled.rowcount != 1:
        db.rollback()
        raise TwiggyError("CANNOT_CANCEL", f"The order is {order.status}. It can only be cancelled before the "
                                           "kitchen starts preparing it.")
    db.add(OrderEvent(order_id=order.id, status="CANCELLED", at=time.time()))
    db.commit()
    db.refresh(order)
    events.publish(user.id, "order", {"order_id": order.id, "status": order.status})
    return order_view(order)


def usual_dishes(db: Session, user: User, limit: int = 3) -> list[dict]:
    """Preference memory: what this user orders most, ignoring cancelled orders."""
    rows = db.execute(select(OrderItem.dish_id, Order.restaurant_id)
                      .join(Order, Order.id == OrderItem.order_id)
                      .where(Order.user_id == user.id, Order.status != "CANCELLED"))
    result = []
    for (dish_id, restaurant_id), times in Counter(tuple(row) for row in rows).most_common(limit):
        result.append({"dish_id": dish_id, "name": catalog.get_dish(dish_id).name, "restaurant_id": restaurant_id,
                       "restaurant_name": catalog.get_restaurant(restaurant_id).name, "times_ordered": times})
    return result
