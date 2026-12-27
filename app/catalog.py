"""Seeds the database from the dataset, then keeps the menu in memory.

Restaurants and dishes never change while the app runs, so searching 3,000 dishes
in memory avoids a slow query to Neon on every search.
"""
import json
import math

from sqlalchemy import func, insert, select

from . import config
from .db import Base, SessionLocal, engine
from .errors import TwiggyError
from .models import Dish, Restaurant

RESTAURANTS: dict[str, Restaurant] = {}
DISHES: dict[str, Dish] = {}
MENUS: dict[str, list[Dish]] = {}

# Used when a user gives only a city.
CITY_CENTRES = {
    "Bengaluru": (12.9716, 77.5946), "Mumbai": (19.0700, 72.8800), "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867), "Chennai": (13.0827, 80.2707), "Pune": (18.5204, 73.8567),
}
CITY_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi", "madras": "Chennai",
                "poona": "Pune"}

ROAD_FACTOR = 1.3     # roads are longer than a straight line
RIDER_SPEED_KMH = 25


def load() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(Dish)) == 0:
            for model, name in ((Restaurant, "restaurants"), (Dish, "dishes")):
                rows = json.loads((config.ROOT / "data" / f"{name}.json").read_text(encoding="utf-8"))
                db.execute(insert(model), rows)
            db.commit()
        for cache in (RESTAURANTS, DISHES, MENUS):
            cache.clear()
        for restaurant in db.scalars(select(Restaurant).order_by(Restaurant.id)):
            RESTAURANTS[restaurant.id] = restaurant
            MENUS[restaurant.id] = []
        for dish in db.scalars(select(Dish).order_by(Dish.id)):
            DISHES[dish.id] = dish
            MENUS[dish.restaurant_id].append(dish)
        db.expunge_all()


def normalise_city(city: str) -> str:
    value = city.strip().lower()
    for name in CITY_CENTRES:
        if value == name.lower():
            return name
    if value in CITY_ALIASES:
        return CITY_ALIASES[value]
    raise TwiggyError("CITY_NOT_SERVED", f"Twiggy delivers in: {', '.join(CITY_CENTRES)}.", 422)


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Haversine formula: distance between two points on a sphere."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2)
    return 2 * 6371 * math.asin(math.sqrt(a))


def travel_minutes(user, restaurant: Restaurant) -> int:
    km = distance_km(user.lat, user.lng, restaurant.lat, restaurant.lng) * ROAD_FACTOR
    return math.ceil(km / RIDER_SPEED_KMH * 60)


def get_restaurant(restaurant_id: str) -> Restaurant:
    restaurant = RESTAURANTS.get(restaurant_id.strip().upper())
    if not restaurant:
        raise TwiggyError("RESTAURANT_NOT_FOUND", f"There is no restaurant {restaurant_id[:20]!r}.", 404)
    return restaurant


def get_dish(dish_id: str) -> Dish:
    dish = DISHES.get(dish_id.strip().upper())
    if not dish:
        raise TwiggyError("DISH_NOT_FOUND", f"There is no dish {dish_id[:20]!r}. Use an id from search or a menu.", 404)
    return dish
