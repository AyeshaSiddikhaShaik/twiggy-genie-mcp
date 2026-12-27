from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from sqlalchemy.orm import Session

from app.models import CartItem, Dish, Order, Restaurant
from app.schemas import (
    CartItemResponse,
    CartResponse,
    DishResponse,
    MenuResponse,
    OrderItemResponse,
    OrderResponse,
    RestaurantResponse,
)
from app.utils import calculate_eta_minutes
from app.assets import (
    deduplicate_exact_dishes,
    dish_category,
    dish_image_url,
    restaurant_image_url,
)


@dataclass(frozen=True)
class ToolCall:
    tool: str
    arguments: dict[str, object]
    result: str


class CommerceTools:
    def __init__(self, db: Session, user_id: str | None = None) -> None:
        self.db = db
        self.user_id = user_id

    def _cart_query(self, session_id: str):
        query = self.db.query(CartItem).filter(
            CartItem.session_id == session_id
        )
        if self.user_id is None:
            return query.filter(CartItem.user_id.is_(None))
        return query.filter(CartItem.user_id == self.user_id)

    def search_restaurants(
        self,
        *,
        city: str | None = None,
        cuisine: str | None = None,
        is_open: bool | None = None,
    ) -> list[RestaurantResponse]:
        query = self.db.query(Restaurant)
        if city is not None:
            query = query.filter(Restaurant.city == city)
        if cuisine is not None:
            query = query.filter(Restaurant.cuisine == cuisine)
        if is_open is not None:
            query = query.filter(Restaurant.is_open == is_open)
        return [
            RestaurantResponse.model_validate(item)
            for item in query.order_by(Restaurant.id).all()
        ]

    def get_menu(
        self,
        *,
        restaurant_id: str,
        veg_type: Literal["veg", "egg", "nonveg"] | None = None,
        jain_friendly: bool | None = None,
        exclude_allergens: tuple[str, ...] = (),
    ) -> MenuResponse:
        restaurant = self.db.get(Restaurant, restaurant_id)
        if restaurant is None:
            raise LookupError("Restaurant not found")

        excluded = {item.lower() for item in exclude_allergens}
        dishes = deduplicate_exact_dishes([
            dish
            for dish in self.db.query(Dish)
            .filter(Dish.restaurant_id == restaurant_id)
            .all()
            if (veg_type is None or dish.veg_type == veg_type)
            and (jain_friendly is None or dish.jain_friendly == jain_friendly)
            and not excluded.intersection(item.lower() for item in dish.allergens)
        ])
        restaurant_response = RestaurantResponse.model_validate(restaurant)
        restaurant_response.image_url = restaurant_image_url(restaurant.id)
        dish_responses: list[DishResponse] = []
        for dish in sorted(dishes, key=lambda item: item.id):
            dish_response = DishResponse.model_validate(dish)
            dish_response.image_url = dish_image_url(dish.name)
            dish_response.category = dish_category(dish.name)
            dish_responses.append(dish_response)
        return MenuResponse(
            restaurant=restaurant_response,
            dishes=dish_responses,
        )

    def add_to_cart(
        self,
        *,
        session_id: str,
        dish_id: str,
        quantity: int = 1,
    ) -> CartResponse:
        dish = self.db.get(Dish, dish_id)
        if dish is None:
            raise LookupError("Dish not found")
        restaurant = self.db.get(Restaurant, dish.restaurant_id)
        if restaurant is None or not restaurant.is_open:
            raise PermissionError("Restaurant is currently closed")

        cart_items = self._cart_query(session_id).all()
        if cart_items and cart_items[0].restaurant_id != dish.restaurant_id:
            raise ValueError("Single-restaurant cart enforced")

        cart_item = next(
            (item for item in cart_items if item.dish_id == dish_id),
            None,
        )
        if cart_item is None:
            self.db.add(
                CartItem(
                    session_id=session_id,
                    user_id=self.user_id,
                    dish_id=dish_id,
                    restaurant_id=dish.restaurant_id,
                    quantity=quantity,
                )
            )
        else:
            cart_item.quantity += quantity
        self.db.commit()
        return self.get_cart(session_id=session_id)

    def get_cart(self, *, session_id: str) -> CartResponse:
        cart_items = self._cart_query(session_id).order_by(CartItem.id).all()
        if not cart_items:
            return CartResponse(items=[], subtotal=0.0, restaurant=None)

        restaurant = self.db.get(Restaurant, cart_items[0].restaurant_id)
        items: list[CartItemResponse] = []
        subtotal = 0.0
        for cart_item in cart_items:
            dish = self.db.get(Dish, cart_item.dish_id)
            if dish is None:
                continue
            unit_price = float(dish.price)
            line_total = unit_price * cart_item.quantity
            subtotal += line_total
            items.append(
                CartItemResponse(
                    dish_id=dish.id,
                    name=dish.name,
                    quantity=cart_item.quantity,
                    unit_price=unit_price,
                    line_total=line_total,
                )
            )
        return CartResponse(
            items=items,
            subtotal=subtotal,
            restaurant=(
                RestaurantResponse.model_validate(restaurant)
                if restaurant is not None
                else None
            ),
        )

    def clear_cart(self, *, session_id: str) -> dict[str, str]:
        self._cart_query(session_id).delete(synchronize_session=False)
        self.db.commit()
        return {"status": "cleared"}

    def remove_item(
        self,
        *,
        session_id: str,
        dish_id: str,
    ) -> CartResponse:
        deleted = self._cart_query(session_id).filter(
            CartItem.dish_id == dish_id
        ).delete(synchronize_session=False)
        if deleted == 0:
            raise LookupError("Dish is not in the cart")
        self.db.commit()
        return self.get_cart(session_id=session_id)

    def set_quantity(
        self,
        *,
        session_id: str,
        dish_id: str,
        quantity: int,
    ) -> CartResponse:
        cart_item = self._cart_query(session_id).filter(
            CartItem.dish_id == dish_id
        ).first()
        if cart_item is None:
            raise LookupError("Dish is not in the cart")
        cart_item.quantity = quantity
        self.db.commit()
        return self.get_cart(session_id=session_id)

    def swap_item(
        self,
        *,
        session_id: str,
        old_dish_id: str,
        new_dish_id: str,
    ) -> CartResponse:
        old_item = self._cart_query(session_id).filter(
            CartItem.dish_id == old_dish_id
        ).first()
        new_dish = self.db.get(Dish, new_dish_id)
        if old_item is None or new_dish is None:
            raise LookupError("Cart item or replacement dish not found")
        if old_item.restaurant_id != new_dish.restaurant_id:
            raise ValueError("Replacement must come from the same restaurant")
        old_item.dish_id = new_dish.id
        old_item.restaurant_id = new_dish.restaurant_id
        self.db.commit()
        return self.get_cart(session_id=session_id)

    def place_order(
        self,
        *,
        session_id: str,
        delivery_address: str,
        user_lat: float,
        user_lng: float,
        confirmed: bool,
    ) -> OrderResponse:
        if not confirmed:
            raise PermissionError("Order confirmation required")

        cart_items = self._cart_query(session_id).order_by(CartItem.id).all()
        if not cart_items:
            raise LookupError("Cart is empty")

        restaurant = self.db.get(Restaurant, cart_items[0].restaurant_id)
        if restaurant is None or not restaurant.is_open:
            raise PermissionError("Restaurant is currently closed")

        order_items: list[OrderItemResponse] = []
        items_json: list[dict[str, object]] = []
        total_price = 0.0
        max_prep_minutes = 0
        for cart_item in cart_items:
            dish = self.db.get(Dish, cart_item.dish_id)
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
            user_lat,
            user_lng,
        )
        order = Order(
            id=uuid4().hex,
            session_id=session_id,
            user_id=self.user_id,
            restaurant_id=restaurant.id,
            items_json=items_json,
            delivery_address=delivery_address,
            user_lat=user_lat,
            user_lng=user_lng,
            total_price=total_price,
            eta_minutes=eta_minutes,
            status="PLACED",
            created_at=datetime.now(UTC),
        )
        self.db.add(order)
        self.db.flush()
        self._cart_query(session_id).delete(synchronize_session=False)
        self.db.commit()
        self.db.refresh(order)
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


TOOL_SCHEMAS: list[dict[str, object]] = [
    {
        "name": "search_restaurants",
        "description": "Search restaurants by city, cuisine, or open status.",
        "input_schema": {
            "type": "object",
            "properties": {
                "city": {"type": "string"},
                "cuisine": {"type": "string"},
                "is_open": {"type": "boolean"},
            },
        },
    },
    {
        "name": "get_menu",
        "description": "Read a restaurant menu with diet and allergen filters.",
        "input_schema": {
            "type": "object",
            "required": ["restaurant_id"],
            "properties": {
                "restaurant_id": {"type": "string"},
                "veg_type": {"enum": ["veg", "egg", "nonveg"]},
                "jain_friendly": {"type": "boolean"},
                "exclude_allergens": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
]
