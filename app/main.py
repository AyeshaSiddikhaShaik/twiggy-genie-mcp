from contextlib import asynccontextmanager
from datetime import UTC, datetime
import json
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from agent.runner import get_audit, run_turn
from app.database import Base, engine, get_db
from app.models import CartItem, Dish, Order, Restaurant
from app.schemas import (
    AgentTurnRequest,
    AgentTurnResponse,
    CartAddRequest,
    CartItemResponse,
    CartResponse,
    DishResponse,
    HealthResponse,
    MenuResponse,
    OrderCreateRequest,
    OrderItemResponse,
    OrderResponse,
    RestaurantResponse,
)
from app.seed import seed_database
from app.utils import calculate_eta_minutes


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    seed_database()
    yield


app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

EVAL_RESULTS_PATH = (
    Path(__file__).resolve().parents[1]
    / "artifacts"
    / "m6-eval-results.json"
)


@app.post("/agent/turn", response_model=AgentTurnResponse)
def agent_turn(
    request: AgentTurnRequest,
    db: Session = Depends(get_db),
) -> AgentTurnResponse:
    return run_turn(db, request)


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
        "executed_count",
        "hard_safety_failure_count",
        "expectation_failure_count",
        "hard_safety_pass",
        "poison_ids_observed",
        "poison_ids_missing",
    )
    return {
        key: results[key]
        for key in summary_keys
        if key in results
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
        RestaurantResponse.model_validate(restaurant)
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
    return RestaurantResponse.model_validate(restaurant)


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

    return MenuResponse(
        restaurant=RestaurantResponse.model_validate(restaurant),
        dishes=[
            DishResponse.model_validate(dish)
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
        .filter(CartItem.session_id == request.session_id)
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
        .filter(CartItem.session_id == session_id)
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
            RestaurantResponse.model_validate(restaurant)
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
        .filter(CartItem.session_id == session_id)
        .delete(synchronize_session=False)
    )
    db.commit()
    return {"status": "cleared"}


@app.post("/orders", response_model=OrderResponse)
def create_order(
    request: OrderCreateRequest,
    db: Session = Depends(get_db),
) -> OrderResponse:
    cart_items = (
        db.query(CartItem)
        .filter(CartItem.session_id == request.session_id)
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

    restaurant = db.get(Restaurant, cart_items[0].restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Restaurant is currently closed and cannot accept orders",
        )

    order_items: list[OrderItemResponse] = []
    items_json: list[dict[str, object]] = []
    total_price = 0.0
    max_prep_minutes = 0

    for cart_item in cart_items:
        dish = db.get(Dish, cart_item.dish_id)
        if dish is None:
            continue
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
    order = Order(
        id=uuid4().hex,
        session_id=request.session_id,
        restaurant_id=restaurant.id,
        items_json=items_json,
        delivery_address=request.delivery_address,
        user_lat=request.user_lat,
        user_lng=request.user_lng,
        total_price=total_price,
        eta_minutes=eta_minutes,
        status="confirmed",
        created_at=datetime.now(UTC),
    )

    db.add(order)
    db.flush()
    (
        db.query(CartItem)
        .filter(CartItem.session_id == request.session_id)
        .delete(synchronize_session=False)
    )
    db.commit()
    db.refresh(order)

    return OrderResponse(
        id=order.id,
        session_id=order.session_id,
        restaurant_id=order.restaurant_id,
        items=order_items,
        delivery_address=order.delivery_address,
        user_lat=order.user_lat,
        user_lng=order.user_lng,
        total_price=order.total_price,
        eta_minutes=order.eta_minutes,
        status=order.status,
        created_at=order.created_at,
    )
