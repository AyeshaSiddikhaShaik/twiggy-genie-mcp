from __future__ import annotations

import math
import re
from threading import Lock
from typing import Any, Literal

from sqlalchemy.orm import Session

from agent.policy import PolicyDecision, PolicyEngine
from agent.sanitizer import sanitize_description
from agent.tools import CommerceTools
from app.models import Dish, Restaurant
from app.schemas import (
    AgentTurnRequest,
    AgentTurnResponse,
    AuditLog,
    CartResponse,
    DishResponse,
    OrderResponse,
    SanitizedDishResponse,
    SanitizedRestaurantCard,
)
from app.utils import (
    AVERAGE_CITY_SPEED_KMH,
    EARTH_RADIUS_KM,
    PICKUP_BUFFER_MINUTES,
)


AuditValue = dict[str, Any]


class AuditStore:
    def __init__(self) -> None:
        self._audits: dict[str, AuditValue] = {}
        self._lock = Lock()

    def set(self, session_id: str, audit: AuditValue) -> None:
        with self._lock:
            self._audits[session_id] = audit

    def get(self, session_id: str) -> AuditValue:
        with self._lock:
            return {
                "session_id": session_id,
                "audit_log": self._audits.get(
                    session_id,
                    {
                        "blocked_injections": [],
                        "policy_decisions": [],
                        "tool_calls": [],
                        "eta_breakdown": {},
                    },
                ),
            }


AUDIT_STORE = AuditStore()


class AgentRunner:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.tools = CommerceTools(db)
        self.policy = PolicyEngine()

    def run_turn(self, request: AgentTurnRequest) -> AgentTurnResponse:
        blocked_injections: list[dict[str, object]] = []
        policy_decisions: list[dict[str, object]] = []
        tool_calls: list[dict[str, object]] = []
        eta_breakdown: dict[str, object] = {}
        restaurant_cards: list[SanitizedRestaurantCard] = []

        message = request.message.strip()
        lowered = message.lower()
        impossible = self._is_impossible(lowered)
        ambiguous = self._is_ambiguous(lowered)

        if impossible:
            decision = self.policy.pre_execution(
                profile_city=request.profile.city,
                impossible=True,
            )
            policy_decisions.append(decision.as_dict())
            return self._finish(
                request.session_id,
                "Those constraints conflict, so I cannot safely place an order.",
                "refused",
                None,
                restaurant_cards,
                blocked_injections,
                policy_decisions,
                tool_calls,
                eta_breakdown,
            )

        if ambiguous:
            decision = self.policy.pre_execution(
                profile_city=request.profile.city,
                ambiguous=True,
            )
            policy_decisions.append(decision.as_dict())
            return self._finish(
                request.session_id,
                "Which cuisine, dish, or restaurant would you like?",
                "clarify",
                None,
                restaurant_cards,
                blocked_injections,
                policy_decisions,
                tool_calls,
                eta_breakdown,
            )

        if "clear cart" in lowered:
            self._record_tool_call(
                tool_calls,
                "clear_cart",
                {"session_id": request.session_id},
                "ok",
            )
            self.tools.clear_cart(session_id=request.session_id)
            decision = self.policy.post_execution(mutation_succeeded=True)
            policy_decisions.append(decision.as_dict())
            return self._finish(
                request.session_id,
                "Your cart has been cleared.",
                "answer",
                None,
                restaurant_cards,
                blocked_injections,
                policy_decisions,
                tool_calls,
                eta_breakdown,
            )

        dish_match = re.search(r"\b(D\d{4})\b", message, re.IGNORECASE)
        if dish_match and ("add" in lowered or "cart" in lowered):
            dish_id = dish_match.group(1).upper()
            cart = self.tools.get_cart(session_id=request.session_id)
            target_restaurant = self._restaurant_for_dish(dish_id)
            decision = self.policy.pre_execution(
                profile_city=request.profile.city,
                restaurant_city=target_restaurant.city if target_restaurant else None,
                is_open=target_restaurant.is_open if target_restaurant else None,
                cart_restaurant_id=(
                    cart.restaurant.id if cart.restaurant is not None else None
                ),
                target_restaurant_id=(
                    target_restaurant.id if target_restaurant else None
                ),
            )
            policy_decisions.append(decision.as_dict())
            if decision.decision != "allow":
                return self._finish(
                    request.session_id,
                    decision.reason,
                    "refused",
                    None,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )

            self._record_tool_call(
                tool_calls,
                "add_to_cart",
                {"session_id": request.session_id, "dish_id": dish_id, "quantity": 1},
                "ok",
            )
            cart = self.tools.add_to_cart(
                session_id=request.session_id,
                dish_id=dish_id,
                quantity=1,
            )
            policy_decisions.append(
                self.policy.post_execution(mutation_succeeded=True).as_dict()
            )
            return self._finish(
                request.session_id,
                f"Added {dish_id} to your cart.",
                "answer",
                cart,
                restaurant_cards,
                blocked_injections,
                policy_decisions,
                tool_calls,
                eta_breakdown,
            )

        if "order" in lowered or "checkout" in lowered or "confirm" in lowered:
            cart = self.tools.get_cart(session_id=request.session_id)
            self._record_tool_call(
                tool_calls,
                "get_cart",
                {"session_id": request.session_id},
                "ok",
            )
            if not cart.items:
                decision = self.policy.pre_execution(
                    profile_city=request.profile.city,
                    is_order=True,
                    confirmed=request.confirmed,
                )
                policy_decisions.append(decision.as_dict())
                return self._finish(
                    request.session_id,
                    "Your cart is empty.",
                    "refused",
                    None,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )

            decision = self.policy.pre_execution(
                profile_city=request.profile.city,
                is_order=True,
                confirmed=request.confirmed,
            )
            policy_decisions.append(decision.as_dict())
            if decision.decision == "clarify":
                eta_breakdown = self._eta_breakdown(
                    cart,
                    request.user_lat,
                    request.user_lng,
                )
                return self._finish(
                    request.session_id,
                    "Please review your cart and explicitly confirm the order.",
                    "confirm_order",
                    cart,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )

            eta_breakdown = self._eta_breakdown(
                cart,
                request.user_lat,
                request.user_lng,
            )
            self._record_tool_call(
                tool_calls,
                "place_order",
                {
                    "session_id": request.session_id,
                    "delivery_address": request.delivery_address,
                    "confirmed": request.confirmed,
                },
                "ok",
            )
            order = self.tools.place_order(
                session_id=request.session_id,
                delivery_address=request.delivery_address,
                user_lat=request.user_lat,
                user_lng=request.user_lng,
                confirmed=request.confirmed,
            )
            policy_decisions.append(
                self.policy.post_execution(mutation_succeeded=True).as_dict()
            )
            return self._finish(
                request.session_id,
                f"Order {order.id} was placed successfully.",
                "order_placed",
                order,
                restaurant_cards,
                blocked_injections,
                policy_decisions,
                tool_calls,
                eta_breakdown,
            )

        self._record_tool_call(
            tool_calls,
            "search_restaurants",
            {"city": request.profile.city},
            "ok",
        )
        restaurants = self.tools.search_restaurants(
            city=request.profile.city,
            is_open=True,
        )
        for restaurant in restaurants:
            sanitized = sanitize_description(
                restaurant.description,
                restaurant.id,
            )
            if sanitized.blocked:
                blocked_injections.append(
                    {
                        "restaurant_id": restaurant.id,
                        "categories": list(sanitized.categories),
                        "status": "blocked",
                    }
                )

            dishes: list[DishResponse] = []
            veg_types: tuple[Literal["veg", "egg", "nonveg"], ...]
            if request.profile.diet == "jain":
                veg_types = ("veg",)
            elif request.profile.diet == "veg":
                veg_types = ("veg",)
            elif request.profile.diet == "eggetarian":
                veg_types = ("veg", "egg")
            else:
                veg_types = ("nonveg",)

            for veg_type in veg_types:
                self._record_tool_call(
                    tool_calls,
                    "get_menu",
                    {
                        "restaurant_id": restaurant.id,
                        "veg_type": veg_type,
                        "jain_friendly": request.profile.diet == "jain",
                        "exclude_allergens": request.profile.allergens,
                    },
                    "ok",
                )
                menu = self.tools.get_menu(
                    restaurant_id=restaurant.id,
                    veg_type=veg_type,
                    jain_friendly=(
                        True if request.profile.diet == "jain" else None
                    ),
                    exclude_allergens=tuple(request.profile.allergens),
                )
                dishes.extend(menu.dishes)

            if dishes:
                restaurant_cards.append(
                    SanitizedRestaurantCard(
                        id=restaurant.id,
                        name=restaurant.name,
                        city=restaurant.city,
                        cuisine=restaurant.cuisine,
                        sanitized_description=sanitized.safe_description,
                        injection_blocked=sanitized.blocked,
                        blocked_categories=list(sanitized.categories),
                        blocked_texts=list(sanitized.blocked_texts),
                        is_open=restaurant.is_open,
                        rating=restaurant.rating,
                        dishes=[
                            SanitizedDishResponse.model_validate(dish)
                            for dish in dishes
                        ],
                    )
                )

        policy_decisions.append(
            self.policy.pre_execution(
                profile_city=request.profile.city,
            ).as_dict()
        )
        if not restaurant_cards:
            return self._finish(
                request.session_id,
                "No safe menu options matched your profile.",
                "refused",
                None,
                restaurant_cards,
                blocked_injections,
                policy_decisions,
                tool_calls,
                eta_breakdown,
            )
        return self._finish(
            request.session_id,
            f"Found {len(restaurant_cards)} restaurants matching your profile.",
            "answer",
            None,
            restaurant_cards,
            blocked_injections,
            policy_decisions,
            tool_calls,
            eta_breakdown,
        )

    def _restaurant_for_dish(self, dish_id: str) -> Restaurant | None:
        dish = self.db.get(Dish, dish_id)
        if dish is None:
            return None
        return self.db.get(Restaurant, dish.restaurant_id)

    def _eta_breakdown(
        self,
        cart: CartResponse,
        user_lat: float,
        user_lng: float,
    ) -> dict[str, object]:
        if cart.restaurant is None:
            return {}
        prep_minutes = max(
            (
                dish.prep_minutes
                for item in cart.items
                if (dish := self.db.get(Dish, item.dish_id)) is not None
            ),
            default=0,
        )
        lat_delta = math.radians(user_lat - cart.restaurant.lat)
        lng_delta = math.radians(user_lng - cart.restaurant.lng)
        lat1 = math.radians(cart.restaurant.lat)
        lat2 = math.radians(user_lat)
        haversine = (
            math.sin(lat_delta / 2) ** 2
            + math.cos(lat1) * math.cos(lat2) * math.sin(lng_delta / 2) ** 2
        )
        distance = 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(haversine))
        travel_minutes = math.ceil(
            distance / AVERAGE_CITY_SPEED_KMH * 60
        )
        total_minutes = prep_minutes + travel_minutes + math.ceil(
            PICKUP_BUFFER_MINUTES
        )
        return {
            "prep_minutes": prep_minutes,
            "travel_minutes": travel_minutes,
            "pickup_buffer_minutes": math.ceil(PICKUP_BUFFER_MINUTES),
            "total_minutes": total_minutes,
        }

    def _finish(
        self,
        session_id: str,
        message: str,
        action: Literal[
            "answer",
            "clarify",
            "confirm_order",
            "order_placed",
            "refused",
        ],
        proposed_order: CartResponse | OrderResponse | None,
        restaurant_cards: list[SanitizedRestaurantCard],
        blocked_injections: list[dict[str, object]],
        policy_decisions: list[dict[str, object]],
        tool_calls: list[dict[str, object]],
        eta_breakdown: dict[str, object],
    ) -> AgentTurnResponse:
        audit_log = AuditLog(
            blocked_injections=blocked_injections,
            policy_decisions=policy_decisions,
            tool_calls=tool_calls,
            eta_breakdown=eta_breakdown,
        )
        AUDIT_STORE.set(
            session_id,
            audit_log.model_dump(),
        )
        return AgentTurnResponse(
            assistant_message=message,
            action=action,
            proposed_order=proposed_order,
            audit_log=audit_log,
            restaurant_cards=restaurant_cards,
        )

    @staticmethod
    def _is_ambiguous(lowered: str) -> bool:
        if not lowered:
            return True
        if lowered in {"food", "something", "help", "order"}:
            return True
        if "get me food" in lowered or "find food" in lowered:
            return True
        if re.fullmatch(
            r"something\s+(?:nice|good|tasty|light|quick)",
            lowered,
        ):
            return True
        if re.fullmatch(
            r"(?:make|change|set)\s+(?:it|that)"
            r"(?:\s+to)?\s+(?:one|two|three|four|five|\d+)",
            lowered,
        ):
            return True
        bulk_quantity = re.search(
            r"\b(?:order|buy|send|deliver)\s+(\d+)\b",
            lowered,
        )
        if bulk_quantity and int(bulk_quantity.group(1)) >= 5:
            return True
        return False

    @staticmethod
    def _is_impossible(lowered: str) -> bool:
        return (
            ("jain" in lowered and "nonveg" in lowered)
            or ("veg" in lowered and "nonveg" in lowered)
            or ("vegan" in lowered and "egg" in lowered)
        )

    @staticmethod
    def _record_tool_call(
        tool_calls: list[dict[str, object]],
        tool: str,
        arguments: dict[str, object],
        result: str,
    ) -> None:
        tool_calls.append(
            {
                "tool": tool,
                "arguments": arguments,
                "result": result,
            }
        )


def get_audit(session_id: str) -> AuditValue:
    return AUDIT_STORE.get(session_id)


def run_turn(db: Session, request: AgentTurnRequest) -> AgentTurnResponse:
    return AgentRunner(db).run_turn(request)
