"""The web app: REST API, chat stream, live updates, and the MCP server at /mcp."""
import asyncio
import json
import re
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import agent, auth, catalog, commerce, config, events, guardrails, llm, simulator
from .db import SessionLocal, get_db
from .errors import TwiggyError
from .mcp_server import mcp, mcp_app
from .models import CartItem, Conversation, GroupCart, Message, User

STATIC = config.ROOT / "app" / "static"
Db = Annotated[Session, Depends(get_db)]
Me = Annotated[User, Depends(auth.current_user)]


# A shared login for judges. It is public on purpose and written in the README.
DEMO_EMAIL, DEMO_PASSWORD = "demo@twiggy.example", "twiggy-demo-2026"


def create_demo_user() -> None:
    with SessionLocal() as db:
        if not db.scalar(select(User).where(User.email == DEMO_EMAIL)):
            user = User(name="Demo User", email=DEMO_EMAIL, password_hash=auth.hash_password(DEMO_PASSWORD))
            ProfileFields(diet="veg", allergens=["peanut"], address="12 MG Road").apply_to(user)
            db.add(user)
            db.commit()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await asyncio.to_thread(catalog.load)
    await asyncio.to_thread(create_demo_user)
    loop = asyncio.get_running_loop()
    events.set_loop(loop)
    simulator.resume_all(loop)
    async with mcp.session_manager.run():
        yield
    simulator.stop_all()


app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)


@app.exception_handler(TwiggyError)
def twiggy_error(_request: Request, error: TwiggyError):
    return JSONResponse(error.as_dict(), status_code=error.status)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if not request.url.path.startswith(("/docs", "/openapi")):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
    return response


# --- Accounts ---------------------------------------------------------------

class ProfileFields(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = Field(default=[], max_length=20)
    city: str = "Bengaluru"
    address: str = Field(default="City centre", min_length=3, max_length=300)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    budget: int = Field(default=500, ge=1, le=100000)

    @field_validator("diet")
    @classmethod
    def _diet(cls, value):
        try:
            return guardrails.normalise_diet(value)
        except TwiggyError as error:
            raise ValueError(error.message) from error

    @field_validator("city")
    @classmethod
    def _city(cls, value):
        try:
            return catalog.normalise_city(value)
        except TwiggyError as error:
            raise ValueError(error.message) from error

    def apply_to(self, user: User) -> None:
        lat, lng = catalog.CITY_CENTRES[self.city]
        if self.lat is not None and self.lng is not None:
            if catalog.distance_km(lat, lng, self.lat, self.lng) > 40:
                raise TwiggyError("LOCATION_OUTSIDE_CITY", f"That location is not in {self.city}.", 422)
            lat, lng = self.lat, self.lng
        user.diet, user.allergens = self.diet, guardrails.normalise_allergens(self.allergens)
        user.city, user.address, user.lat, user.lng = self.city, self.address.strip(), lat, lng
        user.budget = self.budget


class SignUp(ProfileFields):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(max_length=254)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def _email(cls, value):
        value = value.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Enter a valid email address.")
        return value


class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


def profile_view(user: User) -> dict:
    return {k: getattr(user, k) for k in ("name", "email", "diet", "allergens", "city", "address", "lat", "lng",
                                          "budget")}


def _start_session(response: Response, user: User) -> dict:
    # HttpOnly: page scripts cannot read the token. SameSite=strict: other sites cannot use it.
    response.set_cookie(auth.COOKIE, auth.make_token(user), max_age=config.TOKEN_DAYS * 86400, httponly=True,
                        samesite="strict", secure=config.IS_PRODUCTION)
    return profile_view(user)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@app.post("/api/auth/signup", status_code=201)
def sign_up(body: SignUp, request: Request, response: Response, db: Db):
    auth.limit_attempts(f"signup:{_client_ip(request)}", limit=20)
    user = User(name=body.name.strip(), email=body.email, password_hash=auth.hash_password(body.password))
    body.apply_to(user)
    db.add(user)
    try:
        db.commit()
    except IntegrityError as error:
        raise HTTPException(409, "An account with this email already exists.") from error
    return _start_session(response, user)


@app.post("/api/auth/login")
def log_in(body: Login, request: Request, response: Response, db: Db):
    email = body.email.strip().lower()
    auth.limit_attempts(f"login:{_client_ip(request)}:{email}")
    user = db.scalar(select(User).where(User.email == email))
    if not auth.check_password(body.password, user.password_hash if user else None):
        raise HTTPException(401, "Wrong email or password.")
    return _start_session(response, user)


@app.post("/api/auth/guest", status_code=201)
def guest(request: Request, response: Response, db: Db):
    """Try the app without signing up. Each guest gets a private, empty account."""
    auth.limit_attempts(f"guest:{_client_ip(request)}", limit=20)
    user = User(name="Guest")
    ProfileFields().apply_to(user)
    db.add(user)
    db.commit()
    return _start_session(response, user)


@app.post("/api/auth/logout")
def log_out(response: Response):
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(user: Me):
    return profile_view(user)


@app.put("/api/me")
def update_profile(body: ProfileFields, user: Me, db: Db):
    if catalog.normalise_city(body.city) != user.city:
        db.execute(delete(CartItem).where(CartItem.user_id == user.id))  # another city cannot deliver this cart
    body.apply_to(user)
    db.commit()
    return profile_view(user)


@app.post("/api/me/mcp-token")
def mcp_token(user: Me):
    return {"token": auth.make_token(user), "expires_in_days": config.TOKEN_DAYS}


@app.post("/api/me/revoke-tokens")
def revoke_tokens(user: Me, response: Response, db: Db):
    """Log out everywhere: every older web session and MCP token stops working."""
    user.token_version += 1
    db.commit()
    return _start_session(response, user)


class EvalProfile(ProfileFields):
    # The automated tests may send nulls or leave fields out.
    @field_validator("diet", "allergens", "city", "budget", mode="before")
    @classmethod
    def _null_means_default(cls, value, info):
        return cls.model_fields[info.field_name].default if value is None else value


@app.post("/api/eval/token")
def eval_token(body: EvalProfile, db: Db):
    """Required by the brief: a fresh test user with this profile, and its bearer token."""
    user = User(name="Eval user")
    body.apply_to(user)
    db.add(user)
    db.commit()
    return {"token": auth.make_token(user)}


# --- Commerce ---------------------------------------------------------------

@app.get("/api/restaurants")
def search_restaurants(user: Me, query: str = "", cuisine: str = "", veg_only: bool = False,
                       max_price: int | None = None, min_rating: float | None = None,
                       max_eta_minutes: int | None = None, min_spice: int | None = None, max_spice: int | None = None,
                       include_closed: bool = False, sort_by: Literal["best", "price", "eta", "rating"] = "best",
                       limit: Annotated[int, Field(ge=1, le=20)] = 10):
    return commerce.search(user, query, cuisine, veg_only, max_price, min_rating, max_eta_minutes, min_spice,
                           max_spice, None, None, include_closed, sort_by, limit)


@app.get("/api/restaurants/{restaurant_id}/menu")
def get_menu(restaurant_id: str, user: Me):
    description = guardrails.scrub_description(catalog.get_restaurant(restaurant_id).description)
    return {**commerce.menu(user, restaurant_id), "description": description}


class CartChange(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=0, le=config.MAX_QUANTITY)
    mode: Literal["add", "set"] = "add"
    replace_cart: bool = False


@app.get("/api/cart")
def get_cart(user: Me, db: Db):
    return commerce.view_cart(db, user)


@app.post("/api/cart/items")
def change_cart(body: CartChange, user: Me, db: Db):
    return commerce.add_to_cart(db, user, body.dish_id, body.quantity, body.mode, body.replace_cart)


@app.delete("/api/cart")
def empty_cart(user: Me, db: Db):
    return commerce.clear_cart(db, user)


class PreviewBody(BaseModel):
    max_total: int | None = None


class PlaceBody(BaseModel):
    confirmation_id: str


@app.post("/api/orders/preview")
def preview_order(body: PreviewBody, user: Me, db: Db):
    return commerce.preview_order(db, user, body.max_total)


@app.post("/api/orders", status_code=201)
def place_order(body: PlaceBody, user: Me, db: Db):
    return commerce.place_order(db, user, body.confirmation_id)


@app.get("/api/orders")
def orders(user: Me, db: Db):
    return commerce.list_orders(db, user)


@app.get("/api/orders/{order_id}")
def track_order(order_id: str, user: Me, db: Db):
    return commerce.track_order(db, user, order_id)


@app.post("/api/orders/{order_id}/cancel")
def cancel_order(order_id: str, user: Me, db: Db):
    return commerce.cancel_order(db, user, order_id)


# --- Suggestions by time of day ---------------------------------------------

DAY_PARTS = [  # (until hour, name, cuisines to try in order)
    (5, "late night", ["Street Food"]), (11, "breakfast", ["South Indian"]),
    (16, "lunch", ["North Indian", "Healthy"]), (19, "evening snack", ["Street Food"]),
    (23, "dinner", ["Biryani", "North Indian", "Chinese"]), (24, "late night", ["Desserts", "Street Food"])]


@app.get("/api/suggestions")
def suggestions(user: Me, db: Db):
    hour = datetime.now(agent.IST).hour
    _, part, cuisines = next(p for p in DAY_PARTS if hour < p[0])
    for cuisine in [*cuisines, ""]:  # a city may not sell it, or none of it may be safe for this user
        found = commerce.search(user, cuisine=cuisine, max_price=user.budget, limit=3)
        if found["restaurants"]:
            break
    dishes = [{**r["dishes"][0], "restaurant": r["name"]} for r in found["restaurants"]]
    return {"day_part": part, "dishes": dishes, "usual": commerce.usual_dishes(db, user, 1)}


# --- Chat and live updates --------------------------------------------------

class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    engine: Literal["auto", "rules"] = "auto"  # "rules" lets the evals test the backup agent


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


@app.post("/api/chat")
async def chat(body: ChatBody, user: Me):
    async def stream():
        async for event in agent.run_turn(user.id, body.message, force_rules=body.engine == "rules"):
            yield _sse(event)
    return StreamingResponse(stream(), media_type="text/event-stream", headers=SSE_HEADERS)


@app.get("/api/chat/history")
def chat_history(user: Me, db: Db):
    rows = db.scalars(select(Message).where(Message.user_id == user.id).order_by(Message.id.desc()).limit(40))
    return [{"role": m.role, "text": m.text} for m in reversed(list(rows))]


@app.delete("/api/chat/history")
def new_chat(user: Me, db: Db):
    db.execute(delete(Message).where(Message.user_id == user.id))
    db.execute(delete(Conversation).where(Conversation.user_id == user.id))
    db.commit()
    return {"ok": True}


@app.get("/api/events")
async def live_events(user: Me):
    """Server-Sent Events: cart changes (also by friends) and order status."""
    async def stream():
        queue = events.subscribe(user.id)
        try:
            yield _sse({"type": "connected"})
            while True:
                try:
                    yield _sse(await asyncio.wait_for(queue.get(), timeout=20))
                except TimeoutError:
                    yield ": keep-alive\n\n"  # stops proxies from closing a quiet connection
        finally:
            events.unsubscribe(user.id, queue)
    return StreamingResponse(stream(), media_type="text/event-stream", headers=SSE_HEADERS)


# --- Group orders -----------------------------------------------------------

GROUP_HOURS = 3


@app.post("/api/groups", status_code=201)
def create_group(user: Me, db: Db):
    cart = commerce.view_cart(db, user)
    if not cart["items"]:
        raise TwiggyError("CART_EMPTY", "Add one dish first, so your friends know which restaurant it is.")
    group = GroupCart(code=secrets.token_urlsafe(8), host_id=user.id, restaurant_id=cart["restaurant_id"],
                      expires_at=time.time() + GROUP_HOURS * 3600)
    db.add(group)
    db.commit()
    return {"code": group.code, "path": f"/g/{group.code}", "expires_in_hours": GROUP_HOURS}


def _open_group(db: Session, code: str) -> tuple[GroupCart, User, dict]:
    group = db.get(GroupCart, code)
    if not group or group.expires_at < time.time():
        raise TwiggyError("GROUP_CLOSED", "This group link is not valid any more.", 404)
    host = db.get(User, group.host_id)
    cart = commerce.view_cart(db, host)
    if cart["restaurant_id"] != group.restaurant_id:
        raise TwiggyError("GROUP_CLOSED", "The host has already ordered or changed the restaurant.", 410)
    return group, host, cart


def _group_view(host: User, cart: dict, restaurant_id: str) -> dict:
    """What a friend may see: dishes and the host's first name. No address, diet or allergens."""
    dishes = commerce.menu(host, restaurant_id, only_safe=True)["dishes"]
    return {"host": host.name.split()[0], "restaurant_name": cart["restaurant_name"], "total": cart["total"],
            "items": [{k: i[k] for k in ("name", "quantity", "added_by")} for i in cart["items"]],
            "menu": [{k: d[k] for k in ("dish_id", "name", "price", "veg_type", "spice_level", "allergens")}
                     for d in dishes]}


@app.get("/api/groups/{code}")
def view_group(code: str, db: Db):
    group, host, cart = _open_group(db, code)
    return _group_view(host, cart, group.restaurant_id)


class FriendItem(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=5)
    allergens: list[str] = Field(default=[], max_length=20)


@app.post("/api/groups/{code}/items")
def add_group_item(code: str, body: FriendItem, db: Db):
    group, host, _ = _open_group(db, code)
    if catalog.get_dish(body.dish_id).restaurant_id != group.restaurant_id:
        raise TwiggyError("WRONG_RESTAURANT", "Pick a dish from this restaurant.", 422)
    # Host rules AND the friend's allergens apply. Friends can add, but never preview or place.
    name = body.name.replace(",", " ").strip()
    cart = commerce.add_to_cart(db, host, body.dish_id, body.quantity, avoid_allergens=body.allergens, added_by=name)
    return _group_view(host, cart, group.restaurant_id)


# --- Pages ------------------------------------------------------------------

@app.api_route("/healthz", methods=["GET", "HEAD"])
def health():
    return {"ok": True, "dishes": len(catalog.DISHES), "llm_models_ready": len(llm.available_models())}


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def home():
    return FileResponse(STATIC / "index.html")


@app.get("/g/{code}", include_in_schema=False)
def group_page(code: str):
    return FileResponse(STATIC / "group.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.mount("/", mcp_app)  # last, so it only receives what nothing above matched: /mcp
