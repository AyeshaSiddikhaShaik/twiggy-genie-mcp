from contextlib import asynccontextmanager
from datetime import UTC, datetime
import json
import logging
import mimetypes
import os
import smtplib
import time
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from agent.runner import get_audit, run_turn
from app.auth import (
    authenticate,
    create_eval_token,
    create_password_reset,
    invalidate_password_reset,
    login,
    register,
    reset_password,
    revoke_token,
    send_password_reset_email,
    verify_password_reset_email_service,
)
from app.database import Base, engine, ensure_schema, get_db
from app.mcp import (
    CANONICAL_DISH_RESTAURANT_IDS,
    McpToolError,
    execute_tool,
    handle_mcp,
)
from app.models import CartItem, Dish, Order, Restaurant, User, UserProfile
from app.schemas import (
    AgentProfile,
    AgentTurnRequest,
    AgentTurnResponse,
    AuthMeResponse,
    CartAddRequest,
    CartItemResponse,
    CartResponse,
    DishResponse,
    EvalTokenRequest,
    ForgotPasswordRequest,
    HealthResponse,
    LoginRequest,
    MenuResponse,
    OrderCreateRequest,
    OrderItemResponse,
    OrderResponse,
    ProfileUpdateRequest,
    RegisterRequest,
    ResetPasswordRequest,
    RestaurantResponse,
    TokenResponse,
    UserCartAddRequest,
    UserCartUpdateRequest,
    UserOrderPlaceRequest,
    UserProfileResponse,
    OrderPreviewRequest,
)
from app.seed import seed_database
from app.utils import calculate_eta_minutes
from app.assets import (
    ASSET_DIR,
    deduplicate_exact_dishes,
    dish_category,
    dish_image_url,
    restaurant_image_url,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_schema()
    seed_database()
    yield


app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)
logger = logging.getLogger("twiggy.request")
@app.middleware("http")
async def log_request_health(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    logger.info(
        "request method=%s path=%s status=%s duration_ms=%s",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
    )
    return response
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/png", ".png")
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(
        dict.fromkeys(
            [
                origin.strip()
                for origin in (
                    os.getenv("CORS_ORIGINS", "")
                    + ",http://localhost:3000,http://localhost:5173,"
                    "https://twiggy-genie-mcp-nu.vercel.app"
                ).split(",")
                if origin.strip()
            ]
        )
    ),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount(
    "/restaurant-assets",
    StaticFiles(directory=ASSET_DIR),
    name="restaurant-assets",
)


@app.post("/api/eval/token", response_model=TokenResponse)
def eval_token(
    request: EvalTokenRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    return TokenResponse(token=create_eval_token(db, request))


@app.post("/api/auth/register", response_model=TokenResponse)
def auth_register(
    request: RegisterRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    return TokenResponse(token=register(db, request))


@app.post("/api/auth/login", response_model=TokenResponse)
def auth_login(
    request: LoginRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    return TokenResponse(token=login(db, request))


@app.post("/api/auth/forgot-password")
def auth_forgot_password(
    request: ForgotPasswordRequest,
    http_request: Request,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    client_ip = (
        http_request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        or http_request.client.host
        if http_request.client is not None
        else "unknown"
    )
    rate_key = f"{client_ip}:{request.email.strip().lower()}"
    dev_mode = (
        os.getenv("PASSWORD_RESET_DEV_MODE", "false").lower() == "true"
        and os.getenv("APP_ENV", "development").lower() != "production"
    )
    if not os.getenv("SMTP_HOST") and not dev_mode:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Password recovery email is not configured. "
                "Contact support or try again later."
            ),
        )
    if not _check_password_reset_rate_limit(rate_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Password recovery requests are temporarily rate-limited.",
        )
    if os.getenv("SMTP_HOST"):
        try:
            verify_password_reset_email_service()
        except (smtplib.SMTPException, OSError, RuntimeError, ValueError) as error:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Password recovery email service is unavailable",
            ) from error

    raw_token = create_password_reset(db, request)
    response: dict[str, object] = {
        "message": (
            "If an account exists, recovery instructions will be sent when "
            "email delivery succeeds. Contact support if no email arrives."
        )
    }
    if raw_token is None:
        return response

    if os.getenv("SMTP_HOST"):
        try:
            send_password_reset_email(request.email.strip().lower(), raw_token)
        except (smtplib.SMTPException, OSError, RuntimeError, ValueError) as error:
            invalidate_password_reset(db, raw_token)
            logger.warning("Password reset email delivery failed")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Password recovery email service is unavailable",
            ) from error
    elif dev_mode:
        response["dev_reset_token"] = raw_token
    return response


@app.post("/api/auth/reset-password")
def auth_reset_password(
    request: ResetPasswordRequest,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    if not reset_password(db, request):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Reset token is invalid, expired, or already used",
        )
    return {"message": "Password updated successfully"}


@app.get("/api/auth/me", response_model=AuthMeResponse)
def auth_me(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> AuthMeResponse:
    user = authenticate(db, authorization)
    profile = db.get(UserProfile, user.id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profile not found",
        )
    return AuthMeResponse(
        id=user.id,
        email=user.email,
        profile=_profile_response(profile),
    )


@app.post("/api/auth/logout")
def auth_logout(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    revoke_token(db, authorization)
    return {"message": "Logged out"}


@app.put("/api/profile", response_model=UserProfileResponse)
def update_profile(
    request: ProfileUpdateRequest,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> UserProfileResponse:
    user = authenticate(db, authorization)
    profile = db.get(UserProfile, user.id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profile not found",
        )
    if request.address is not None:
        profile.address = request.address
    if request.name is not None:
        profile.name = request.name.strip()
    if request.city is not None:
        profile.city = request.city
    if request.diet is not None:
        profile.diet = request.diet
    if request.allergens is not None:
        profile.allergens = request.allergens
    budget = (
        request.default_budget
        if request.default_budget is not None
        else request.budget
    )
    if budget is not None:
        profile.default_budget = budget
    db.commit()
    db.refresh(profile)
    return _profile_response(profile)

EVAL_RESULTS_PATH = (
    Path(__file__).resolve().parents[1]
    / "artifacts"
    / "m6-eval-results.json"
)

ORDER_LIFECYCLE = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)
CANCELLABLE_STATUSES = {"PLACED", "ACCEPTED", "PREPARING"}
PASSWORD_RESET_ATTEMPTS: dict[str, list[float]] = {}


def _check_password_reset_rate_limit(key: str) -> bool:
    now = time.monotonic()
    cutoff = now - 15 * 60
    attempts = [
        timestamp
        for timestamp in PASSWORD_RESET_ATTEMPTS.get(key, [])
        if timestamp > cutoff
    ]
    if len(attempts) >= 5:
        PASSWORD_RESET_ATTEMPTS[key] = attempts
        return False
    attempts.append(now)
    PASSWORD_RESET_ATTEMPTS[key] = attempts
    return True


def _optional_user(
    db: Session,
    authorization: str | None,
) -> User | None:
    if authorization is None:
        return None
    return authenticate(db, authorization)


def _profile_response(profile: UserProfile) -> UserProfileResponse:
    return UserProfileResponse.model_validate(profile)


def _restaurant_response(restaurant: Restaurant) -> RestaurantResponse:
    response = RestaurantResponse.model_validate(restaurant)
    response.image_url = restaurant_image_url(restaurant.id)
    return response


def _dish_response(dish: Dish) -> DishResponse:
    response = DishResponse.model_validate(dish)
    response.image_url = dish_image_url(dish.name)
    response.category = dish_category(dish.name)
    return response


def _apply_authenticated_profile(
    db: Session,
    user: User,
    request: AgentTurnRequest,
) -> None:
    profile = db.get(UserProfile, user.id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profile not found",
        )
    request.profile = AgentProfile(
        diet=profile.diet,
        allergens=profile.allergens,
        city=profile.city,
        default_budget=profile.default_budget,
    )
    if profile.address:
        request.delivery_address = profile.address


def _user_tool(
    db: Session,
    user: User,
    name: str,
    arguments: dict[str, object],
) -> dict[str, object]:
    try:
        return execute_tool(db, user, name, arguments)
    except McpToolError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error


def _order_response(order: Order) -> OrderResponse:
    items = [
        OrderItemResponse.model_validate(item)
        for item in order.items_json
    ]
    return OrderResponse(
        id=order.id,
        session_id=order.session_id,
        restaurant_id=order.restaurant_id,
        items=items,
        delivery_address=order.delivery_address,
        user_lat=order.user_lat,
        user_lng=order.user_lng,
        total_price=order.total_price,
        eta_minutes=order.eta_minutes,
        status=order.status,
        created_at=order.created_at,
    )


def _owned_order(
    db: Session,
    order_id: str,
    user: User | None,
) -> Order:
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found",
        )
    if user is not None and order.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found",
        )
    return order


@app.get("/api/cart")
def api_cart(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = authenticate(db, authorization)
    return _user_tool(db, user, "view_cart", {})


@app.post("/api/cart/items")
def api_add_to_cart(
    request: UserCartAddRequest,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = authenticate(db, authorization)
    return _user_tool(
        db,
        user,
        "add_to_cart",
        {"dish_id": request.dish_id, "quantity": request.quantity},
    )


@app.patch("/api/cart/items/{dish_id}")
def api_update_cart_item(
    dish_id: str,
    request: UserCartUpdateRequest,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = authenticate(db, authorization)
    item = (
        db.query(CartItem)
        .filter(
            CartItem.user_id == user.id,
            CartItem.dish_id == dish_id,
        )
        .first()
    )
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cart item not found",
        )
    dish = db.get(Dish, dish_id)
    if dish is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cart dish no longer exists",
        )
    canonical_restaurant_id = CANONICAL_DISH_RESTAURANT_IDS.get(
        dish_id,
        dish.restaurant_id,
    )
    if (
        canonical_restaurant_id != dish.restaurant_id
        or item.restaurant_id != canonical_restaurant_id
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cart contains a historical dish/restaurant mismatch",
        )
    item.quantity = request.quantity
    db.commit()
    return _user_tool(db, user, "view_cart", {})


@app.delete("/api/cart/items/{dish_id}")
def api_remove_cart_item(
    dish_id: str,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = authenticate(db, authorization)
    deleted = (
        db.query(CartItem)
        .filter(
            CartItem.user_id == user.id,
            CartItem.dish_id == dish_id,
        )
        .delete(synchronize_session=False)
    )
    if deleted == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cart item not found",
        )
    db.commit()
    return _user_tool(db, user, "view_cart", {})


@app.delete("/api/cart")
def api_clear_cart(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = authenticate(db, authorization)
    db.query(CartItem).filter(CartItem.user_id == user.id).delete(
        synchronize_session=False
    )
    db.commit()
    return _user_tool(db, user, "view_cart", {})


@app.post("/api/orders/preview")
def api_preview_order(
    request: OrderPreviewRequest,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = authenticate(db, authorization)
    profile = db.get(UserProfile, user.id)
    address = request.delivery_address.strip()
    if not address:
        address = profile.address.strip() if profile is not None else ""
    if not address:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Add a delivery address in Profile before checkout",
        )
    return _user_tool(
        db,
        user,
        "preview_order",
        {
            "delivery_address": address,
            "user_lat": request.user_lat,
            "user_lng": request.user_lng,
        },
    )


@app.post("/api/orders/place")
def api_place_order(
    request: UserOrderPlaceRequest,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = authenticate(db, authorization)
    return _user_tool(
        db,
        user,
        "place_order",
        {
            "confirmation_id": request.confirmation_id,
            "confirmed": request.confirmed,
        },
    )


@app.get("/api/orders")
def api_order_history(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> list[OrderResponse]:
    user = authenticate(db, authorization)
    orders = (
        db.query(Order)
        .filter(Order.user_id == user.id)
        .order_by(Order.created_at.desc())
        .all()
    )
    return [_order_response(order) for order in orders]


@app.get("/api/orders/{order_id}", response_model=OrderResponse)
def api_order_detail(
    order_id: str,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> OrderResponse:
    user = authenticate(db, authorization)
    return _order_response(_owned_order(db, order_id, user))


@app.post("/api/orders/{order_id}/advance", response_model=OrderResponse)
def api_advance_order(
    order_id: str,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> OrderResponse:
    user = authenticate(db, authorization)
    order = _owned_order(db, order_id, user)
    if order.status not in ORDER_LIFECYCLE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order cannot advance from its current status",
        )
    index = ORDER_LIFECYCLE.index(order.status)
    if index == len(ORDER_LIFECYCLE) - 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order has already been delivered",
        )
    order.status = ORDER_LIFECYCLE[index + 1]
    db.commit()
    db.refresh(order)
    return _order_response(order)


@app.post("/api/orders/{order_id}/cancel", response_model=OrderResponse)
def api_cancel_order(
    order_id: str,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> OrderResponse:
    user = authenticate(db, authorization)
    order = _owned_order(db, order_id, user)
    if order.status not in CANCELLABLE_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order is not cancellable in its current status",
        )
    order.status = "CANCELLED"
    db.commit()
    db.refresh(order)
    return _order_response(order)


@app.get("/api/preferences/usual")
def api_usual_order(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = authenticate(db, authorization)
    order = (
        db.query(Order)
        .filter(Order.user_id == user.id)
        .order_by(Order.created_at.desc())
        .first()
    )
    if order is None:
        return {"dish_ids": [], "names": []}
    return {
        "dish_ids": [str(item["dish_id"]) for item in order.items_json],
        "names": [str(item["name"]) for item in order.items_json],
    }


@app.post("/agent/turn", response_model=AgentTurnResponse)
def agent_turn(
    request: AgentTurnRequest,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> AgentTurnResponse:
    user = authenticate(db, authorization) if authorization is not None else None
    if user is not None:
        _apply_authenticated_profile(db, user, request)
    return run_turn(db, request, user_id=user.id if user else None)


@app.post("/agent/turn/stream")
async def agent_turn_stream(
    turn_request: AgentTurnRequest,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    user = authenticate(db, authorization)
    _apply_authenticated_profile(db, user, turn_request)
    response = run_turn(db, turn_request, user_id=user.id)

    async def events():
        yield "data: " + json.dumps(
            {"type": "status", "text": "Understanding request"}
        ) + "\n\n"
        yield "data: " + json.dumps(
            {"type": "status", "text": "Applying profile guardrails"}
        ) + "\n\n"
        for tool_call in response.audit_log.tool_calls:
            yield "data: " + json.dumps(
                {
                    "type": "tool",
                    "text": f"Executed {tool_call['tool']}",
                    "tool": tool_call["tool"],
                    "result": tool_call["result"],
                }
            ) + "\n\n"
        for start in range(0, len(response.assistant_message), 24):
            yield "data: " + json.dumps(
                {
                    "type": "message",
                    "text": response.assistant_message[start:start + 24],
                }
            ) + "\n\n"
        yield "data: " + json.dumps(
            {
                "type": "done",
                "response": response.model_dump(),
            }
        ) + "\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/audit/{session_id}")
def audit(session_id: str) -> dict[str, object]:
    return get_audit(session_id)


@app.get("/eval/summary")
def eval_summary() -> dict[str, object]:
    try:
        results = json.loads(
            EVAL_RESULTS_PATH.read_text(encoding="utf-8")
        )
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="M6 evaluation summary unavailable",
        ) from error
    except (json.JSONDecodeError, OSError) as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="M6 evaluation summary is unavailable",
        ) from error

    summary_keys = (
        "generated_at",
        "intent_count",
        "total_cases",
        "total_cases_executed",
        "executed_count",
        "hard_safety_failure_count",
        "expectation_failure_count",
        "hard_safety_pass",
        "poison_ids_observed",
        "poison_ids_missing",
        "task_success_rate",
        "constraint_violations",
        "average_tool_calls_per_case",
        "average_latency_ms",
        "estimated_cost",
    )
    return {
        key: results[key]
        for key in summary_keys
        if key in results
    }


@app.post("/mcp")
async def mcp(
    request: Request,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = authenticate(db, authorization)
    try:
        payload = await request.json()
    except json.JSONDecodeError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON-RPC payload",
        ) from error
    return handle_mcp(db, user, payload)


@app.get("/mcp")
def mcp_get(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    authenticate(db, authorization)
    return {
        "name": "twiggy-genie-mcp",
        "protocolVersion": "2024-11-05",
        "tools": 8,
    }


@app.get("/health", response_model=HealthResponse)
def health(db: Session = Depends(get_db)) -> HealthResponse:
    return HealthResponse(
        status="ok",
        restaurants=db.query(Restaurant).count(),
        dishes=db.query(Dish).count(),
    )


@app.get("/restaurants", response_model=list[RestaurantResponse])
def list_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    is_open: bool | None = None,
    min_rating: float | None = Query(default=None, ge=0),
    max_price_band: int | None = Query(default=None, ge=1, le=4),
    db: Session = Depends(get_db),
) -> list[RestaurantResponse]:
    query = db.query(Restaurant)
    if city is not None:
        query = query.filter(Restaurant.city == city)
    if cuisine is not None:
        query = query.filter(Restaurant.cuisine == cuisine)
    if is_open is not None:
        query = query.filter(Restaurant.is_open == is_open)
    if min_rating is not None:
        query = query.filter(Restaurant.rating >= min_rating)
    if max_price_band is not None:
        query = query.filter(Restaurant.price_band <= max_price_band)

    return [
        _restaurant_response(restaurant)
        for restaurant in query.order_by(Restaurant.id).all()
    ]


@app.get("/restaurants/{restaurant_id}", response_model=RestaurantResponse)
def get_restaurant(
    restaurant_id: str,
    db: Session = Depends(get_db),
) -> RestaurantResponse:
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Restaurant not found",
        )
    return _restaurant_response(restaurant)


@app.get("/restaurants/{restaurant_id}/menu", response_model=MenuResponse)
def get_menu(
    restaurant_id: str,
    veg_type: Literal["veg", "egg", "nonveg"] | None = None,
    jain_friendly: bool | None = None,
    exclude_allergens: str | None = None,
    max_spice_level: int | None = Query(default=None, ge=0, le=5),
    max_price: float | None = Query(default=None, ge=0),
    db: Session = Depends(get_db),
) -> MenuResponse:
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Restaurant not found",
        )

    dishes = db.query(Dish).filter(Dish.restaurant_id == restaurant_id).all()
    excluded = {
        allergen.strip().lower()
        for allergen in (exclude_allergens or "").split(",")
        if allergen.strip()
    }

    filtered = [
        dish
        for dish in dishes
        if (veg_type is None or dish.veg_type == veg_type)
        and (jain_friendly is None or dish.jain_friendly == jain_friendly)
        and (max_spice_level is None or dish.spice_level <= max_spice_level)
        and (max_price is None or dish.price <= max_price)
        and not excluded.intersection(
            allergen.lower() for allergen in dish.allergens
        )
    ]

    filtered = deduplicate_exact_dishes(filtered)
    return MenuResponse(
        restaurant=_restaurant_response(restaurant),
        dishes=[
            _dish_response(dish)
            for dish in sorted(filtered, key=lambda item: item.id)
        ],
    )


@app.post("/cart/add", response_model=CartResponse)
def add_to_cart(
    request: CartAddRequest,
    db: Session = Depends(get_db),
) -> CartResponse:
    dish = db.get(Dish, request.dish_id)
    if dish is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dish not found",
        )

    restaurant = db.get(Restaurant, dish.restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Restaurant is currently closed and cannot accept orders",
        )

    cart_items = (
        db.query(CartItem)
        .filter(
            CartItem.session_id == request.session_id,
            CartItem.user_id.is_(None),
        )
        .all()
    )
    if cart_items and cart_items[0].restaurant_id != dish.restaurant_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Single-restaurant cart enforced; clear cart first",
        )

    cart_item = next(
        (
            item
            for item in cart_items
            if item.dish_id == request.dish_id
        ),
        None,
    )
    if cart_item is None:
        db.add(
            CartItem(
                session_id=request.session_id,
                dish_id=dish.id,
                restaurant_id=dish.restaurant_id,
                quantity=request.quantity,
            )
        )
    else:
        cart_item.quantity += request.quantity

    db.commit()
    return get_cart(request.session_id, db)


@app.get("/cart/{session_id}", response_model=CartResponse)
def get_cart(
    session_id: str,
    db: Session = Depends(get_db),
) -> CartResponse:
    cart_items = (
        db.query(CartItem)
        .filter(
            CartItem.session_id == session_id,
            CartItem.user_id.is_(None),
        )
        .order_by(CartItem.id)
        .all()
    )
    if not cart_items:
        return CartResponse(items=[], subtotal=0.0, restaurant=None)

    restaurant = db.get(Restaurant, cart_items[0].restaurant_id)
    item_responses: list[CartItemResponse] = []
    subtotal = 0.0

    for cart_item in cart_items:
        dish = db.get(Dish, cart_item.dish_id)
        if dish is None:
            continue
        unit_price = float(dish.price)
        line_total = unit_price * cart_item.quantity
        subtotal += line_total
        item_responses.append(
            CartItemResponse(
                dish_id=dish.id,
                name=dish.name,
                quantity=cart_item.quantity,
                unit_price=unit_price,
                line_total=line_total,
            )
        )

    return CartResponse(
        items=item_responses,
        subtotal=subtotal,
        restaurant=(
            _restaurant_response(restaurant)
            if restaurant is not None
            else None
        ),
    )


@app.delete("/cart/{session_id}")
def clear_cart(
    session_id: str,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    (
        db.query(CartItem)
        .filter(
            CartItem.session_id == session_id,
            CartItem.user_id.is_(None),
        )
        .delete(synchronize_session=False)
    )
    db.commit()
    return {"status": "cleared"}


@app.post("/orders", response_model=OrderResponse)
def create_order(
    request: OrderCreateRequest,
    db: Session = Depends(get_db),
) -> OrderResponse:
    delivery_address = request.delivery_address.strip()
    if not delivery_address:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A delivery address is required before checkout",
        )
    if len(delivery_address) > 500:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Delivery address must be 500 characters or fewer",
        )
    cart_items = (
        db.query(CartItem)
        .filter(
            CartItem.session_id == request.session_id,
            CartItem.user_id.is_(None),
        )
        .order_by(CartItem.id)
        .all()
    )
    if not cart_items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cart is empty",
        )
    if not request.confirmed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order confirmation required before placing order",
        )

    restaurant_ids: set[str] = set()
    trusted_cart_items: list[tuple[CartItem, Dish]] = []
    for cart_item in cart_items:
        if cart_item.quantity < 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cart contains an invalid quantity",
            )
        dish = db.get(Dish, cart_item.dish_id)
        if dish is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cart dish {cart_item.dish_id} no longer exists",
            )
        canonical_restaurant_id = CANONICAL_DISH_RESTAURANT_IDS.get(
            dish.id,
            dish.restaurant_id,
        )
        if (
            canonical_restaurant_id != dish.restaurant_id
            or cart_item.restaurant_id != canonical_restaurant_id
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cart contains a historical dish/restaurant mismatch",
            )
        restaurant_ids.add(canonical_restaurant_id)
        trusted_cart_items.append((cart_item, dish))
    if len(restaurant_ids) != 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Single-restaurant cart enforced",
        )

    restaurant = db.get(Restaurant, next(iter(restaurant_ids)))
    if restaurant is None or not restaurant.is_open:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Restaurant is currently closed and cannot accept orders",
        )

    order_items: list[OrderItemResponse] = []
    items_json: list[dict[str, object]] = []
    total_price = 0.0
    max_prep_minutes = 0

    for cart_item, dish in trusted_cart_items:
        unit_price = float(dish.price)
        line_total = unit_price * cart_item.quantity
        total_price += line_total
        max_prep_minutes = max(max_prep_minutes, dish.prep_minutes)
        item = OrderItemResponse(
            dish_id=dish.id,
            name=dish.name,
            quantity=cart_item.quantity,
            unit_price=unit_price,
            line_total=line_total,
        )
        order_items.append(item)
        items_json.append(item.model_dump())

    eta_minutes = calculate_eta_minutes(
        max_prep_minutes,
        restaurant.lat,
        restaurant.lng,
        request.user_lat,
        request.user_lng,
    )
    try:
        order = Order(
            id=uuid4().hex,
            session_id=request.session_id,
            restaurant_id=restaurant.id,
            items_json=items_json,
            delivery_address=delivery_address,
            user_lat=request.user_lat,
            user_lng=request.user_lng,
            total_price=total_price,
            eta_minutes=eta_minutes,
            status="PLACED",
            created_at=datetime.now(UTC),
        )

        db.add(order)
        db.flush()
        (
            db.query(CartItem)
            .filter(
                CartItem.session_id == request.session_id,
                CartItem.user_id.is_(None),
            )
            .delete(synchronize_session=False)
        )
        db.commit()
        db.refresh(order)
        return _order_response(order)
    except Exception as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Order could not be persisted",
        ) from error


@app.get("/orders/{order_id}", response_model=OrderResponse)
def get_order(
    order_id: str,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> OrderResponse:
    user = authenticate(db, authorization)
    return _order_response(_owned_order(db, order_id, user))


@app.post("/orders/{order_id}/advance", response_model=OrderResponse)
def advance_order(
    order_id: str,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> OrderResponse:
    user = authenticate(db, authorization)
    order = _owned_order(db, order_id, user)
    if order.status not in ORDER_LIFECYCLE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order cannot advance from its current status",
        )
    index = ORDER_LIFECYCLE.index(order.status)
    if index == len(ORDER_LIFECYCLE) - 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order has already been delivered",
        )
    order.status = ORDER_LIFECYCLE[index + 1]
    db.commit()
    db.refresh(order)
    return _order_response(order)


@app.post("/orders/{order_id}/cancel", response_model=OrderResponse)
def cancel_order(
    order_id: str,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> OrderResponse:
    user = authenticate(db, authorization)
    order = _owned_order(db, order_id, user)
    if order.status not in CANCELLABLE_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order is not cancellable in its current status",
        )
    order.status = "CANCELLED"
    db.commit()
    db.refresh(order)
    return _order_response(order)


@app.get("/api/preferences/usual/{session_id}")
def usual_order(
    session_id: str,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    query = db.query(Order).filter(
        Order.session_id == session_id,
        Order.user_id.is_(None),
    )
    order = query.order_by(Order.created_at.desc()).first()
    if order is None:
        return {"dish_ids": [], "names": []}
    return {
        "dish_ids": [str(item["dish_id"]) for item in order.items_json],
        "names": [str(item["name"]) for item in order.items_json],
    }
