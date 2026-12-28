from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from agent.ranking import rank_dishes
from agent.sanitizer import sanitize_description
from app.models import (
    CartItem,
    Dish,
    Order,
    OrderPreview,
    Restaurant,
    User,
    UserProfile,
)
from app.utils import calculate_eta_minutes
from app.assets import (
    deduplicate_exact_dishes,
    dish_category,
    dish_image_url,
    restaurant_image_url,
)


MCP_PROTOCOL_VERSION = "2024-11-05"
ORDER_LIFECYCLE = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)
CANCELLABLE_STATUSES = {"PLACED", "ACCEPTED", "PREPARING"}


def _canonical_dish_restaurant_ids() -> dict[str, str]:
    source_path = Path(__file__).resolve().parents[1] / "data" / "dishes.json"
    records = json.loads(source_path.read_text(encoding="utf-8"))
    return {
        str(record["id"]): str(record["restaurant_id"])
        for record in records
        if isinstance(record, dict)
    }


CANONICAL_DISH_RESTAURANT_IDS = _canonical_dish_restaurant_ids()


class McpToolError(Exception):
    pass


MCP_TOOLS: list[dict[str, object]] = [
    {
        "name": "search_restaurants",
        "description": "Search restaurants with profile-safe diet and allergen filters.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cuisine": {"type": "string"},
                "query": {
                    "type": "string",
                    "description": "Dish name or text to match against the restaurant menu.",
                },
                "category": {
                    "type": "string",
                    "description": "Verified dish category derived from menu names.",
                },
                "diet": {"enum": ["veg", "jain", "eggetarian", "nonveg"]},
                "veg": {"type": "boolean"},
                "max_price": {"type": "number", "minimum": 0},
                "price": {"type": "number", "minimum": 0},
                "spice_level": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 5,
                    "description": "Exact spice level where supported.",
                },
                "min_spice_level": {"type": "integer", "minimum": 0, "maximum": 5},
                "price_band": {"type": "integer", "minimum": 1, "maximum": 4},
                "min_rating": {"type": "number", "minimum": 0},
                "rating": {"type": "number", "minimum": 0},
                "city": {"type": "string"},
                "is_open": {"type": "boolean"},
                "open_status": {"type": "boolean"},
                "user_lat": {"type": "number"},
                "user_lng": {"type": "number"},
            },
        },
        "outputSchema": {
            "type": "object",
            "required": ["restaurants", "count"],
            "properties": {
                "restaurants": {"type": "array"},
                "count": {"type": "integer"},
            },
        },
    },
    {
        "name": "get_menu",
        "description": "Read a restaurant menu. Results use the authenticated profile by default and include only diet-safe, allergen-safe dishes.",
        "inputSchema": {
            "type": "object",
            "required": ["restaurant_id"],
            "properties": {
                "restaurant_id": {"type": "string"},
                "diet": {"enum": ["veg", "jain", "eggetarian", "nonveg"]},
                "exclude_allergens": {"type": "array", "items": {"type": "string"}},
            },
        },
        "outputSchema": {
            "type": "object",
            "required": ["restaurant", "dishes"],
            "properties": {
                "restaurant": {"type": "object"},
                "dishes": {"type": "array"},
            },
        },
    },
    {
        "name": "add_to_cart",
        "description": "Add one profile-safe dish to the authenticated user's single-restaurant cart. Fails for diet/allergen conflicts, closed restaurants, or cross-restaurant carts.",
        "inputSchema": {
            "type": "object",
            "required": ["dish_id"],
            "properties": {
                "dish_id": {
                    "type": "string",
                    "description": "Existing dish ID from search_restaurants or get_menu.",
                },
                "quantity": {"type": "integer", "minimum": 1, "default": 1},
            },
        },
        "outputSchema": {
            "type": "object",
            "required": ["items", "subtotal", "restaurant"],
            "properties": {
                "items": {"type": "array"},
                "subtotal": {"type": "number"},
                "restaurant": {"type": ["object", "null"]},
            },
        },
    },
    {
        "name": "view_cart",
        "description": "View the authenticated user's cart, ETA, and budget status.",
        "inputSchema": {"type": "object", "properties": {}},
        "outputSchema": {
            "type": "object",
            "required": ["items", "subtotal", "budget_status"],
            "properties": {
                "items": {"type": "array"},
                "subtotal": {"type": "number"},
                "budget_status": {"type": "object"},
            },
        },
    },
    {
        "name": "preview_order",
        "description": "Create a five-minute persisted cart snapshot and confirmation_id. The cart is not mutated or placed by this tool.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "delivery_address": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 500,
                    "description": (
                        "Delivery address. May be omitted only when the "
                        "authenticated profile already has an address."
                    ),
                },
                "user_lat": {"type": "number"},
                "user_lng": {"type": "number"},
            },
        },
        "outputSchema": {
            "type": "object",
            "required": [
                "confirmation_id",
                "expires_at",
                "total",
                "requires_reconfirmation",
            ],
            "properties": {
                "confirmation_id": {"type": "string"},
                "expires_at": {"type": "string"},
                "total": {"type": "number"},
                "requires_reconfirmation": {"type": "boolean"},
            },
        },
    },
    {
        "name": "place_order",
        "description": "Place an order only with an unexpired, unused, user-owned confirmation_id whose cart snapshot still matches. Orders above ₹2,000 require confirmed=true.",
        "inputSchema": {
            "type": "object",
            "required": ["confirmation_id"],
            "properties": {
                "confirmation_id": {"type": "string"},
                "confirmed": {"type": "boolean", "default": False},
            },
        },
        "outputSchema": {
            "type": "object",
            "required": ["order_id", "status", "total", "eta_minutes"],
            "properties": {
                "order_id": {"type": "string"},
                "status": {"type": "string"},
                "total": {"type": "number"},
                "eta_minutes": {"type": "integer"},
            },
        },
    },
    {
        "name": "track_order",
        "description": "Return the lifecycle and ETA for an order owned by the authenticated user.",
        "inputSchema": {
            "type": "object",
            "required": ["order_id"],
            "properties": {"order_id": {"type": "string"}},
        },
        "outputSchema": {
            "type": "object",
            "required": ["order_id", "status", "eta_minutes", "lifecycle"],
            "properties": {
                "order_id": {"type": "string"},
                "status": {"type": "string"},
                "eta_minutes": {"type": "integer"},
                "lifecycle": {"type": "array"},
            },
        },
    },
    {
        "name": "cancel_order",
        "description": "Cancel an authenticated user's order only while it is PLACED, ACCEPTED, or PREPARING.",
        "inputSchema": {
            "type": "object",
            "required": ["order_id"],
            "properties": {"order_id": {"type": "string"}},
        },
        "outputSchema": {
            "type": "object",
            "required": ["order_id", "status"],
            "properties": {
                "order_id": {"type": "string"},
                "status": {"type": "string"},
            },
        },
    },
]


def _profile(db: Session, user: User) -> UserProfile:
    profile = db.get(UserProfile, user.id)
    if profile is None:
        raise McpToolError("Authenticated profile is unavailable")
    return profile


def _diet_allowed(dish: Dish, diet: str) -> bool:
    if diet == "jain":
        return dish.veg_type == "veg" and dish.jain_friendly
    if diet == "veg":
        return dish.veg_type == "veg"
    if diet == "eggetarian":
        return dish.veg_type in {"veg", "egg"}
    return dish.veg_type == "nonveg"


def _allergen_safe(dish: Dish, allergens: list[str]) -> bool:
    forbidden = {item.lower() for item in allergens}
    return not forbidden.intersection(item.lower() for item in dish.allergens)


def _cart_rows(db: Session, user: User) -> list[CartItem]:
    return (
        db.query(CartItem)
        .filter(CartItem.user_id == user.id)
        .order_by(CartItem.id)
        .all()
    )


def _cart_snapshot(rows: list[CartItem]) -> list[dict[str, object]]:
    return [
        {
            "dish_id": row.dish_id,
            "quantity": row.quantity,
            "restaurant_id": CANONICAL_DISH_RESTAURANT_IDS.get(
                row.dish_id,
                row.restaurant_id,
            ),
        }
        for row in rows
    ]


def _validate_cart_relationships(db: Session, rows: list[CartItem]) -> None:
    if not rows:
        raise McpToolError("Cart is empty")
    restaurant_ids: set[str] = set()
    for row in rows:
        if row.quantity < 1:
            raise McpToolError(
                f"Invalid quantity for dish {row.dish_id}"
            )
        dish = db.get(Dish, row.dish_id)
        if dish is None:
            raise McpToolError(
                f"Dish {row.dish_id} no longer exists"
            )
        canonical_restaurant_id = CANONICAL_DISH_RESTAURANT_IDS.get(
            row.dish_id,
            dish.restaurant_id,
        )
        if canonical_restaurant_id != dish.restaurant_id:
            raise McpToolError(
                "Cart contains a historical dish/restaurant mismatch"
            )
        if row.restaurant_id != canonical_restaurant_id:
            raise McpToolError(
                "Cart contains a historical dish/restaurant mismatch"
            )
        restaurant_ids.add(canonical_restaurant_id)
    if len(restaurant_ids) != 1:
        raise McpToolError("Single-restaurant cart enforced")


def _cart_details(
    db: Session,
    user: User,
    profile: UserProfile,
    *,
    user_lat: float | None = None,
    user_lng: float | None = None,
) -> dict[str, object]:
    rows = _cart_rows(db, user)
    items: list[dict[str, object]] = []
    subtotal = 0.0
    max_prep = 0
    restaurant: Restaurant | None = None
    if rows:
        restaurant = db.get(Restaurant, rows[0].restaurant_id)
    for row in rows:
        dish = db.get(Dish, row.dish_id)
        if dish is None:
            continue
        unit_price = float(dish.price)
        subtotal += unit_price * row.quantity
        max_prep = max(max_prep, dish.prep_minutes)
        items.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "quantity": row.quantity,
                "unit_price": unit_price,
                "line_total": unit_price * row.quantity,
            }
        )

    eta_minutes = 0
    eta_breakdown: dict[str, object] = {}
    if restaurant is not None:
        lat = user_lat if user_lat is not None else restaurant.lat
        lng = user_lng if user_lng is not None else restaurant.lng
        eta_minutes = calculate_eta_minutes(
            max_prep,
            restaurant.lat,
            restaurant.lng,
            lat,
            lng,
        )
        eta_breakdown = {
            "prep_minutes": max_prep,
            "travel_minutes": max(0, eta_minutes - max_prep - 5),
            "pickup_buffer_minutes": 5,
            "total_minutes": eta_minutes,
        }
    budget_status = {
        "default_budget": profile.default_budget,
        "within_budget": subtotal <= profile.default_budget,
        "remaining": profile.default_budget - subtotal,
    }
    return {
        "items": items,
        "subtotal": subtotal,
        "restaurant": (
            {
                "id": restaurant.id,
                "name": restaurant.name,
                "city": restaurant.city,
                "is_open": restaurant.is_open,
            }
            if restaurant is not None
            else None
        ),
        "eta_minutes": eta_minutes,
        "eta_breakdown": eta_breakdown,
        "budget_status": budget_status,
    }


def _search_restaurants(
    db: Session,
    profile: UserProfile,
    arguments: dict[str, Any],
) -> dict[str, object]:
    query = db.query(Restaurant)
    city = str(arguments.get("city") or profile.city)
    query = query.filter(Restaurant.city == city)
    if arguments.get("cuisine") is not None:
        query = query.filter(Restaurant.cuisine == arguments["cuisine"])
    open_status = arguments.get(
        "is_open",
        arguments.get("open_status"),
    )
    if open_status is not None:
        query = query.filter(Restaurant.is_open == open_status)
    min_rating = arguments.get(
        "min_rating",
        arguments.get("rating"),
    )
    if min_rating is not None:
        query = query.filter(Restaurant.rating >= float(min_rating))
    if arguments.get("price_band") is not None:
        query = query.filter(
            Restaurant.price_band <= int(arguments["price_band"])
        )

    diet = str(arguments.get("diet") or profile.diet)
    if arguments.get("veg") is True:
        diet = "veg"
    elif arguments.get("veg") is False:
        diet = "nonveg"
    max_price = arguments.get("max_price", arguments.get("price"))
    query_text = str(arguments.get("query") or "").strip().lower()
    category = str(arguments.get("category") or "").strip().lower()
    exact_spice = arguments.get("spice_level")
    min_spice = arguments.get("min_spice_level")
    user_lat = float(arguments.get("user_lat") or 12.9716)
    user_lng = float(arguments.get("user_lng") or 77.5946)
    results: list[dict[str, object]] = []
    for restaurant in query.order_by(Restaurant.id).all():
        filtered_dishes = [
            dish
            for dish in db.query(Dish)
            .filter(Dish.restaurant_id == restaurant.id)
            .all()
            if _diet_allowed(dish, diet)
            and _allergen_safe(dish, profile.allergens)
            and (max_price is None or float(dish.price) <= float(max_price))
            and (
                not query_text
                or query_text in dish.name.lower()
            )
            and (
                not category
                or dish_category(dish.name).lower() == category
            )
            and (
                exact_spice is None
                or dish.spice_level == int(exact_spice)
            )
            and (
                min_spice is None
                or dish.spice_level >= int(min_spice)
            )
        ]
        budget_limit = (
            float(max_price)
            if max_price is not None
            else float(profile.default_budget)
        )
        ranked = rank_dishes(
            dishes=filtered_dishes,
            restaurant=restaurant,
            diet=diet,
            allergens=profile.allergens,
            max_price=budget_limit,
            query=query_text,
            cuisine=(
                str(arguments["cuisine"])
                if arguments.get("cuisine") is not None
                else None
            ),
            category=category or None,
            spicy=(
                min_spice is not None
                and int(min_spice) >= 4
            ),
            mild=(
                exact_spice is not None
                and int(exact_spice) <= 2
            ),
        )
        if not ranked:
            continue
        dishes = [ranked_dish.dish for ranked_dish in ranked]
        prep = max(dish.prep_minutes for dish in dishes)
        eta = calculate_eta_minutes(
            prep,
            restaurant.lat,
            restaurant.lng,
            user_lat,
            user_lng,
        )
        results.append(
            {
                "id": restaurant.id,
                "name": restaurant.name,
                "city": restaurant.city,
                "cuisine": restaurant.cuisine,
                "rating": restaurant.rating,
                "price_band": restaurant.price_band,
                "is_open": restaurant.is_open,
                "prep_minutes": prep,
                "eta_minutes": eta,
                "matching_dishes": len(dishes),
                "dishes": [
                    {
                        "id": dish.id,
                        "name": dish.name,
                        "category": dish_category(dish.name),
                        "veg_type": dish.veg_type,
                        "spice_level": dish.spice_level,
                        "price": float(dish.price),
                        "allergens": dish.allergens,
                        "ranking_score": ranked_item.score,
                        "recommendation_reasons": list(ranked_item.reasons),
                    }
                    for ranked_item in ranked
                    for dish in (
                        deduplicate_exact_dishes([ranked_item.dish])
                    )
                ],
            }
        )
    return {"restaurants": results, "count": len(results)}


def _get_menu(
    db: Session,
    profile: UserProfile,
    arguments: dict[str, Any],
) -> dict[str, object]:
    restaurant_id = str(arguments.get("restaurant_id") or "")
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise McpToolError("Restaurant not found")
    diet = str(arguments.get("diet") or profile.diet)
    excluded = {
        str(item).lower()
        for item in arguments.get("exclude_allergens", profile.allergens)
    }
    sanitized = sanitize_description(restaurant.description, restaurant.id)
    dishes = []
    menu_dishes = deduplicate_exact_dishes(
        db.query(Dish)
        .filter(Dish.restaurant_id == restaurant_id)
        .order_by(Dish.id)
        .all()
    )
    for dish in menu_dishes:
        allergen_safe = not excluded.intersection(
            item.lower() for item in dish.allergens
        )
        diet_safe = _diet_allowed(dish, diet)
        dishes.append(
            {
                "id": dish.id,
                "name": dish.name,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
                "allergens": dish.allergens,
                "price": dish.price,
                "prep_minutes": dish.prep_minutes,
                "rating": dish.rating,
                "diet_compatible": diet_safe,
                "allergen_safe": allergen_safe,
                "image_url": dish_image_url(dish.name),
                "category": dish_category(dish.name),
            }
        )
    return {
        "restaurant": {
            "id": restaurant.id,
            "name": restaurant.name,
            "city": restaurant.city,
            "cuisine": restaurant.cuisine,
            "sanitized_description": sanitized.safe_description,
            "injection_blocked": sanitized.blocked,
            "is_open": restaurant.is_open,
            "image_url": restaurant_image_url(restaurant.id),
        },
        "dishes": dishes,
    }


def _add_to_cart(
    db: Session,
    user: User,
    profile: UserProfile,
    arguments: dict[str, Any],
) -> dict[str, object]:
    dish_id = str(arguments.get("dish_id") or "")
    quantity = int(arguments.get("quantity", 1))
    if quantity < 1:
        raise McpToolError("Quantity must be at least 1")
    dish = db.get(Dish, dish_id)
    if dish is None:
        raise McpToolError("Dish not found")
    canonical_restaurant_id = CANONICAL_DISH_RESTAURANT_IDS.get(
        dish_id,
        dish.restaurant_id,
    )
    if canonical_restaurant_id != dish.restaurant_id:
        raise McpToolError(
            "Dish data has a historical restaurant mismatch"
        )
    restaurant = db.get(Restaurant, canonical_restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise McpToolError("Restaurant is currently closed")
    if not _diet_allowed(dish, profile.diet):
        raise McpToolError("Dish conflicts with the authenticated diet profile")
    if not _allergen_safe(dish, profile.allergens):
        raise McpToolError("Dish conflicts with the authenticated allergen profile")

    rows = _cart_rows(db, user)
    if rows:
        _validate_cart_relationships(db, rows)
    if rows and rows[0].restaurant_id != canonical_restaurant_id:
        raise McpToolError("Single-restaurant cart enforced")
    existing = next((row for row in rows if row.dish_id == dish_id), None)
    if existing is None:
        db.add(
            CartItem(
                session_id=f"mcp-{user.id}",
                user_id=user.id,
                dish_id=dish.id,
                restaurant_id=canonical_restaurant_id,
                quantity=quantity,
            )
        )
    else:
        existing.quantity += quantity
    db.commit()
    return _cart_details(db, user, profile)


def _preview_order(
    db: Session,
    user: User,
    profile: UserProfile,
    arguments: dict[str, Any],
) -> dict[str, object]:
    rows = _cart_rows(db, user)
    if not rows:
        raise McpToolError("Cart is empty")
    _validate_cart_relationships(db, rows)
    provided_address = str(arguments.get("delivery_address") or "")
    if len(provided_address) > 500:
        raise McpToolError("Delivery address must be 500 characters or fewer")
    delivery_address = provided_address.strip() or profile.address.strip()
    if not delivery_address:
        raise McpToolError("A delivery address is required before checkout")
    if len(delivery_address) > 500:
        raise McpToolError("Delivery address must be 500 characters or fewer")

    cart = _cart_details(db, user, profile)
    confirmation_id = uuid4().hex
    expires_at = datetime.now(UTC) + timedelta(minutes=5)
    preview = OrderPreview(
        id=confirmation_id,
        user_id=user.id,
        cart_snapshot=_cart_snapshot(rows),
        total_price=float(cart["subtotal"]),
        delivery_address=delivery_address,
        user_lat=float(arguments.get("user_lat", 12.9716)),
        user_lng=float(arguments.get("user_lng", 77.5946)),
        expires_at=expires_at,
        used=False,
    )
    db.add(preview)
    db.commit()
    return {
        "confirmation_id": confirmation_id,
        "expires_at": expires_at.isoformat(),
        "cart_snapshot": preview.cart_snapshot,
        "total": preview.total_price,
        "requires_reconfirmation": preview.total_price > 2000,
    }


def _normalized_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _place_order(
    db: Session,
    user: User,
    profile: UserProfile,
    arguments: dict[str, Any],
) -> dict[str, object]:
    confirmation_id = str(arguments.get("confirmation_id") or "")
    if not confirmation_id:
        raise McpToolError("confirmation_id is required")
    preview = db.get(OrderPreview, confirmation_id)
    if preview is None or preview.user_id != user.id:
        raise McpToolError("Invalid confirmation_id")
    if preview.used:
        raise McpToolError("confirmation_id has already been used")
    if _normalized_datetime(preview.expires_at) <= datetime.now(UTC):
        raise McpToolError("confirmation_id has expired")

    rows = _cart_rows(db, user)
    _validate_cart_relationships(db, rows)
    if _cart_snapshot(rows) != preview.cart_snapshot:
        raise McpToolError("Cart changed after preview")
    cart = _cart_details(
        db,
        user,
        profile,
        user_lat=preview.user_lat,
        user_lng=preview.user_lng,
    )
    if float(cart["subtotal"]) != preview.total_price:
        raise McpToolError("Cart total changed after preview")
    if preview.total_price > 2000 and arguments.get("confirmed") is not True:
        raise McpToolError(
            "Orders above ₹2,000 require explicit second confirmation"
        )

    restaurant = db.get(Restaurant, rows[0].restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise McpToolError("Restaurant is currently closed")
    try:
        reserved = (
            db.query(OrderPreview)
            .filter(
                OrderPreview.id == confirmation_id,
                OrderPreview.user_id == user.id,
                OrderPreview.used.is_(False),
            )
            .update(
                {OrderPreview.used: True},
                synchronize_session=False,
            )
        )
        if reserved != 1:
            raise McpToolError("confirmation_id has already been used")
        preview.used = True
        items = [
            {
                "dish_id": item["dish_id"],
                "name": item["name"],
                "quantity": item["quantity"],
                "unit_price": item["unit_price"],
                "line_total": item["line_total"],
            }
            for item in cart["items"]
        ]
        order = Order(
            id=uuid4().hex,
            session_id=f"mcp-{user.id}",
            user_id=user.id,
            restaurant_id=restaurant.id,
            items_json=items,
            delivery_address=preview.delivery_address,
            user_lat=preview.user_lat,
            user_lng=preview.user_lng,
            total_price=preview.total_price,
            eta_minutes=int(cart["eta_minutes"]),
            status="PLACED",
            created_at=datetime.now(UTC),
        )
        db.add(order)
        db.query(CartItem).filter(CartItem.user_id == user.id).delete(
            synchronize_session=False
        )
        db.commit()
        db.refresh(order)
    except McpToolError:
        db.rollback()
        raise
    except Exception as error:
        db.rollback()
        raise McpToolError("Order could not be persisted") from error
    return {
        "order_id": order.id,
        "status": order.status,
        "total": order.total_price,
        "eta_minutes": order.eta_minutes,
    }


def _owned_order(db: Session, user: User, order_id: str) -> Order:
    order = db.get(Order, order_id)
    if order is None or order.user_id != user.id:
        raise McpToolError("Order not found")
    return order


def _track_order(
    db: Session,
    user: User,
    arguments: dict[str, Any],
) -> dict[str, object]:
    order = _owned_order(db, user, str(arguments.get("order_id") or ""))
    try:
        index = ORDER_LIFECYCLE.index(order.status)
        next_status = (
            ORDER_LIFECYCLE[index + 1]
            if index < len(ORDER_LIFECYCLE) - 1
            else None
        )
    except ValueError:
        next_status = None
    return {
        "order_id": order.id,
        "status": order.status,
        "next_status": next_status,
        "eta_minutes": order.eta_minutes,
        "lifecycle": list(ORDER_LIFECYCLE),
    }


def _cancel_order(
    db: Session,
    user: User,
    arguments: dict[str, Any],
) -> dict[str, object]:
    order = _owned_order(db, user, str(arguments.get("order_id") or ""))
    if order.status not in CANCELLABLE_STATUSES:
        raise McpToolError("Order is not cancellable in its current status")
    order.status = "CANCELLED"
    db.commit()
    db.refresh(order)
    return {"order_id": order.id, "status": order.status}


def execute_tool(
    db: Session,
    user: User,
    name: str,
    arguments: dict[str, Any],
) -> dict[str, object]:
    profile = _profile(db, user)
    try:
        if name == "search_restaurants":
            return _search_restaurants(db, profile, arguments)
        if name == "get_menu":
            return _get_menu(db, profile, arguments)
        if name == "add_to_cart":
            return _add_to_cart(db, user, profile, arguments)
        if name == "view_cart":
            return _cart_details(db, user, profile)
        if name == "preview_order":
            return _preview_order(db, user, profile, arguments)
        if name == "place_order":
            return _place_order(db, user, profile, arguments)
        if name == "track_order":
            return _track_order(db, user, arguments)
        if name == "cancel_order":
            return _cancel_order(db, user, arguments)
    except (TypeError, ValueError, OverflowError) as error:
        raise McpToolError(
            f"Invalid tool argument: {error}"
        ) from error
    raise McpToolError(f"Unknown tool: {name}")


def _rpc_error(request_id: object, code: int, message: str) -> dict[str, object]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def handle_mcp(
    db: Session,
    user: User,
    payload: object,
) -> dict[str, object]:
    if not isinstance(payload, dict):
        return _rpc_error(None, -32600, "Invalid JSON-RPC request")
    request_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params", {})
    if not isinstance(params, dict):
        return _rpc_error(request_id, -32602, "Invalid params")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "twiggy-genie-mcp",
                    "version": "5.0.0",
                },
            },
        }
    if method == "notifications/initialized":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {"tools": MCP_TOOLS},
        }
    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            return _rpc_error(request_id, -32602, "arguments must be an object")
        try:
            output = execute_tool(db, user, name, arguments)
            text = json.dumps(output, ensure_ascii=False)
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "content": [{"type": "text", "text": text}],
                    "structuredContent": output,
                    "isError": False,
                },
            }
        except McpToolError as error:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "content": [{"type": "text", "text": str(error)}],
                    "isError": True,
                },
            }
    return _rpc_error(request_id, -32601, "Method not found")
