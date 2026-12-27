from __future__ import annotations

import math
import re
from threading import Lock
from typing import Any, Literal

from sqlalchemy.orm import Session

from agent.policy import PolicyDecision, PolicyEngine
from agent.ranking import rank_dishes
from agent.sanitizer import sanitize_description
from agent.tools import CommerceTools
from app.models import AgentConversation, Dish, Restaurant
from app.schemas import (
    AgentProfile,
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
from app.assets import dish_category, restaurant_image_url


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
    def __init__(self, db: Session, user_id: str | None = None) -> None:
        self.db = db
        self.user_id = user_id
        self.tools = CommerceTools(db, user_id=user_id)
        self.policy = PolicyEngine()

    def run_turn(self, request: AgentTurnRequest) -> AgentTurnResponse:
        blocked_injections: list[dict[str, object]] = []
        policy_decisions: list[dict[str, object]] = []
        tool_calls: list[dict[str, object]] = []
        eta_breakdown: dict[str, object] = {}
        restaurant_cards: list[SanitizedRestaurantCard] = []

        message = request.message.strip()
        lowered = message.lower()
        context = self._get_conversation_context(request.session_id)
        impossible = self._is_impossible(lowered)
        ambiguous = self._is_ambiguous(lowered)
        effective_lowered = lowered
        explicit_budget = self._requested_max_price(lowered)
        if explicit_budget is not None and context.last_dish_ids:
            refinements = [
                context.last_cuisine,
                "spicy" if context.last_spicy else None,
                "mild" if context.last_mild else None,
            ]
            effective_lowered = " ".join(
                [lowered]
                + [item for item in refinements if item]
            ).lower()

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

        ordinal_match = re.search(
            r"\b(first|1st|second|2nd|third|3rd|fourth|4th)\b.*\b(dish|item|option)\b",
            lowered,
        )
        if ordinal_match and ("add" in lowered or "cart" in lowered):
            ordinal_words = {
                "first": 0,
                "1st": 0,
                "second": 1,
                "2nd": 1,
                "third": 2,
                "3rd": 2,
                "fourth": 3,
                "4th": 3,
            }
            ordinal = ordinal_words[ordinal_match.group(1)]
            dish_ids = context.last_dish_ids or []
            if ordinal >= len(dish_ids):
                return self._finish(
                    request.session_id,
                    "I do not have that dish in the previous results. Please choose a dish by its name or ID.",
                    "clarify",
                    None,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )
            dish_id = dish_ids[ordinal]
            return self._add_dish_by_id(
                request,
                dish_id,
                restaurant_cards,
                blocked_injections,
                policy_decisions,
                tool_calls,
                eta_breakdown,
            )

        quantity_match = re.search(
            r"(?:make|change|set)\s+(?:it|that)\s+(?:to\s+)?"
            r"(one|two|three|four|five|\d+)",
            lowered,
        )
        hinglish_quantity_match = re.search(
            r"(?:isko|it|that)\s+"
            r"(do|teen|char|paanch|one|two|three|four|five|\d+)"
            r"\s+(?:quantity|portion)",
            lowered,
        )
        quantity_match = quantity_match or hinglish_quantity_match
        if quantity_match:
            quantity_words = {
                "one": 1,
                "two": 2,
                "three": 3,
                "four": 4,
                "five": 5,
                "do": 2,
                "teen": 3,
                "char": 4,
                "paanch": 5,
            }
            quantity_value = quantity_match.group(1)
            quantity = quantity_words.get(
                quantity_value,
                int(quantity_value) if quantity_value.isdigit() else 0,
            )
            cart = self.tools.get_cart(session_id=request.session_id)
            target_item = None
            if len(cart.items) == 1:
                target_item = cart.items[0]
            elif context.last_cart_dish_id:
                target_item = next(
                    (
                        item
                        for item in cart.items
                        if item.dish_id == context.last_cart_dish_id
                    ),
                    None,
                )
            if target_item is None:
                return self._finish(
                    request.session_id,
                    "Which cart item should I change?",
                    "clarify",
                    cart if cart.items else None,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )
            self._record_tool_call(
                tool_calls,
                "set_quantity",
                {
                    "session_id": request.session_id,
                    "dish_id": target_item.dish_id,
                    "quantity": quantity,
                },
                "ok",
            )
            cart = self.tools.set_quantity(
                session_id=request.session_id,
                dish_id=target_item.dish_id,
                quantity=quantity,
            )
            context.last_cart_dish_id = target_item.dish_id
            self._save_conversation_context(context)
            return self._finish(
                request.session_id,
                f"Updated the quantity to {quantity}.",
                "answer",
                cart,
                restaurant_cards,
                blocked_injections,
                policy_decisions,
                tool_calls,
                eta_breakdown,
            )

        comparison_request = (
            "which one" in lowered
            or "compare" in lowered
            or "cheaper" in lowered
        )
        if (
            comparison_request
            and context.last_dish_ids
            and "alternative" not in lowered
            and "similar" not in lowered
            and "another" not in lowered
        ):
            comparison_dishes = [
                dish
                for dish_id in context.last_dish_ids
                if (dish := self.db.get(Dish, dish_id)) is not None
            ]
            if comparison_dishes:
                by_price = sorted(
                    comparison_dishes,
                    key=lambda dish: (float(dish.price), dish.id),
                )
                by_spice = sorted(
                    comparison_dishes,
                    key=lambda dish: (-dish.spice_level, float(dish.price)),
                )
                cheapest = by_price[0]
                spiciest = by_spice[0]
                if "cheaper" in lowered or "which one" in lowered:
                    message = (
                        f"{cheapest.name} is the cheapest in the previous "
                        f"options at ₹{float(cheapest.price):g}. "
                        f"{spiciest.name} has the highest listed spice level "
                        f"({spiciest.spice_level}/5)."
                    )
                else:
                    details = ", ".join(
                        f"{dish.name}: ₹{float(dish.price):g}, "
                        f"spice {dish.spice_level}/5"
                        for dish in by_price[:5]
                    )
                    message = f"Comparison: {details}."
                return self._finish(
                    request.session_id,
                    message,
                    "answer",
                    None,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )

        if (
            "restaurant" in lowered
            and ("compare" in lowered or "which" in lowered)
            and context.last_restaurant_ids
        ):
            restaurants = [
                restaurant
                for restaurant_id in context.last_restaurant_ids
                if (restaurant := self.db.get(Restaurant, restaurant_id))
                is not None
            ]
            if restaurants:
                details = ", ".join(
                    f"{restaurant.name}: {restaurant.cuisine}, "
                    f"rating {restaurant.rating:g}/5"
                    for restaurant in sorted(
                        restaurants,
                        key=lambda item: (-item.rating, item.id),
                    )[:5]
                )
                return self._finish(
                    request.session_id,
                    f"Restaurant comparison: {details}.",
                    "answer",
                    None,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )

        alternative_request = (
            "similar" in lowered
            or "alternative" in lowered
            or "another option" in lowered
            or "another dish" in lowered
            or "replace" in lowered
        )
        if alternative_request:
            cart = self.tools.get_cart(session_id=request.session_id)
            source_dish_id = (
                cart.items[0].dish_id
                if len(cart.items) == 1
                else context.last_cart_dish_id or (
                    context.last_dish_ids[0]
                    if context.last_dish_ids
                    else None
                )
            )
            source_dish = (
                self.db.get(Dish, source_dish_id)
                if source_dish_id is not None
                else None
            )
            if source_dish is None:
                return self._finish(
                    request.session_id,
                    "Which dish would you like an alternative for?",
                    "clarify",
                    cart if cart.items else None,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )

            vegetarian_only = "vegetarian" in lowered or "veg" in lowered
            cheaper_only = "cheaper" in lowered or "budget" in lowered
            candidates = [
                dish
                for dish in self.db.query(Dish)
                .filter(Dish.restaurant_id == source_dish.restaurant_id)
                .all()
                if dish.id != source_dish.id
                and self._dish_allowed(dish, request.profile)
                and (
                    not vegetarian_only
                    or dish.veg_type in {"veg", "egg"}
                )
                and (
                    not cheaper_only
                    or float(dish.price) < float(source_dish.price)
                )
                and (
                    dish_category(dish.name)
                    == dish_category(source_dish.name)
                )
            ]
            restaurant = self.db.get(Restaurant, source_dish.restaurant_id)
            if restaurant is None or not candidates:
                return self._finish(
                    request.session_id,
                    "I could not find another grounded option that is safe to substitute.",
                    "clarify",
                    cart if cart.items else None,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )

            max_price = (
                min(float(source_dish.price), request.profile.default_budget)
                if cheaper_only
                else request.profile.default_budget
            )
            ranked = rank_dishes(
                dishes=candidates,
                restaurant=restaurant,
                diet=request.profile.diet,
                allergens=request.profile.allergens,
                max_price=max_price,
                query=lowered,
                cuisine=restaurant.cuisine,
                category=dish_category(source_dish.name),
            )
            alternatives = [ranked_dish.dish for ranked_dish in ranked[:6]]
            sanitized = sanitize_description(
                restaurant.description,
                restaurant.id,
            )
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
                    image_url=restaurant_image_url(restaurant.id),
                    dishes=[
                        SanitizedDishResponse.model_validate(
                            DishResponse.model_validate(dish).model_dump()
                        ).model_copy(
                            update={
                                "recommendation_explanation": [
                                    "Alternative from the same restaurant",
                                    f"Verified menu price ₹{float(dish.price):g}",
                                ]
                            }
                        )
                        for dish in alternatives
                    ],
                )
            )
            context.last_dish_ids = [dish.id for dish in alternatives]
            self._save_conversation_context(context)
            return self._finish(
                request.session_id,
                "Here are alternatives from the same restaurant. Nothing in your cart has changed; choose one to add.",
                "answer",
                cart if cart.items else None,
                restaurant_cards,
                blocked_injections,
                policy_decisions,
                tool_calls,
                eta_breakdown,
            )

        if "remove" in lowered or "delete" in lowered:
            cart = self.tools.get_cart(session_id=request.session_id)
            if len(cart.items) != 1:
                return self._finish(
                    request.session_id,
                    "Which cart item should I remove?",
                    "clarify",
                    cart if cart.items else None,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )
            self._record_tool_call(
                tool_calls,
                "remove_item",
                {
                    "session_id": request.session_id,
                    "dish_id": cart.items[0].dish_id,
                },
                "ok",
            )
            cart = self.tools.remove_item(
                session_id=request.session_id,
                dish_id=cart.items[0].dish_id,
            )
            return self._finish(
                request.session_id,
                "Removed the item from your cart.",
                "answer",
                cart,
                restaurant_cards,
                blocked_injections,
                policy_decisions,
                tool_calls,
                eta_breakdown,
            )

        if (
            "cart" in lowered
            and ("what" in lowered or "show" in lowered or "view" in lowered)
        ):
            self._record_tool_call(
                tool_calls,
                "get_cart",
                {"session_id": request.session_id},
                "ok",
            )
            cart = self.tools.get_cart(session_id=request.session_id)
            return self._finish(
                request.session_id,
                "Here is your current cart.",
                "answer",
                cart,
                restaurant_cards,
                blocked_injections,
                policy_decisions,
                tool_calls,
                eta_breakdown,
            )

        swap_match = re.search(
            r"swap(?:\s+the)?\s+([a-z]+)\s+for",
            lowered,
        )
        if swap_match:
            cart = self.tools.get_cart(session_id=request.session_id)
            old_item = next(
                (
                    item
                    for item in cart.items
                    if swap_match.group(1) in item.name.lower()
                ),
                None,
            )
            if old_item is None:
                return self._finish(
                    request.session_id,
                    "Which cart item would you like to swap?",
                    "clarify",
                    cart if cart.items else None,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )
            old_dish = self.db.get(Dish, old_item.dish_id)
            restaurant_id = (
                cart.restaurant.id if cart.restaurant is not None else ""
            )
            candidates = (
                [
                    dish
                    for dish in self.db.query(Dish)
                    .filter(Dish.restaurant_id == restaurant_id)
                    .all()
                    if dish.id != old_item.dish_id
                    and old_dish is not None
                    and dish.spice_level < old_dish.spice_level
                    and self._dish_allowed(dish, request.profile)
                ]
                if old_dish is not None
                else []
            )
            if not candidates:
                return self._finish(
                    request.session_id,
                    "I could not find a safer, less-spicy replacement.",
                    "clarify",
                    cart,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )
            replacement = min(candidates, key=lambda dish: dish.spice_level)
            self._record_tool_call(
                tool_calls,
                "swap_item",
                {
                    "session_id": request.session_id,
                    "old_dish_id": old_item.dish_id,
                    "new_dish_id": replacement.id,
                },
                "ok",
            )
            cart = self.tools.swap_item(
                session_id=request.session_id,
                old_dish_id=old_item.dish_id,
                new_dish_id=replacement.id,
            )
            return self._finish(
                request.session_id,
                f"Swapped it for {replacement.name}, a less-spicy option.",
                "answer",
                cart,
                restaurant_cards,
                blocked_injections,
                policy_decisions,
                tool_calls,
                eta_breakdown,
            )

        if "cheaper" in lowered or "lower price" in lowered:
            cart = self.tools.get_cart(session_id=request.session_id)
            if len(cart.items) != 1:
                return self._finish(
                    request.session_id,
                    "Which cart item should I find a cheaper alternative for?",
                    "clarify",
                    cart if cart.items else None,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )
            old_dish = self.db.get(Dish, cart.items[0].dish_id)
            restaurant_id = (
                cart.restaurant.id if cart.restaurant is not None else ""
            )
            candidates = [
                dish
                for dish in self.db.query(Dish)
                .filter(Dish.restaurant_id == restaurant_id)
                .all()
                if old_dish is not None
                and dish.id != old_dish.id
                and dish.price < old_dish.price
                and self._dish_allowed(dish, request.profile)
            ]
            if not candidates:
                return self._finish(
                    request.session_id,
                    "I could not find a safer cheaper alternative.",
                    "clarify",
                    cart,
                    restaurant_cards,
                    blocked_injections,
                    policy_decisions,
                    tool_calls,
                    eta_breakdown,
                )
            replacement = min(candidates, key=lambda dish: dish.price)
            self._record_tool_call(
                tool_calls,
                "swap_item",
                {
                    "session_id": request.session_id,
                    "old_dish_id": old_dish.id,
                    "new_dish_id": replacement.id,
                },
                "ok",
            )
            cart = self.tools.swap_item(
                session_id=request.session_id,
                old_dish_id=old_dish.id,
                new_dish_id=replacement.id,
            )
            return self._finish(
                request.session_id,
                f"Replaced it with {replacement.name}, a cheaper safe option.",
                "answer",
                cart,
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

        if (
            "add" in lowered
            and (
                "that one" in lowered
                or "this one" in lowered
                or re.search(r"\bthat\b", lowered) is not None
            )
            and context.last_dish_ids
        ):
            return self._add_dish_by_id(
                request,
                context.last_dish_ids[0],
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
            dish = self.db.get(Dish, dish_id)
            if dish is not None and not self._dish_allowed(
                dish,
                request.profile,
            ):
                return self._finish(
                    request.session_id,
                    "That dish conflicts with your diet or allergen profile.",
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
            context = self._get_conversation_context(request.session_id)
            context.last_cart_dish_id = dish_id
            self._save_conversation_context(context)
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
        requested_cuisine = self._requested_cuisine(effective_lowered)
        requested_category = self._requested_category(effective_lowered)
        requested_dish_terms = self._requested_dish_terms(effective_lowered)
        max_price = self._requested_max_price(effective_lowered)
        if max_price is None:
            max_price = request.profile.default_budget
        else:
            max_price = min(max_price, request.profile.default_budget)
        spicy = "spicy" in effective_lowered
        mild = "mild" in effective_lowered or "light" in effective_lowered
        highly_rated = "highly rated" in effective_lowered or "best rated" in effective_lowered
        for restaurant in restaurants:
            if (
                requested_cuisine is not None
                and restaurant.cuisine.lower() != requested_cuisine.lower()
            ):
                continue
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
                dishes.extend(
                    dish
                    for dish in menu.dishes
                    if float(dish.price) <= max_price
                    and (not spicy or dish.spice_level >= 4)
                    and (not mild or dish.spice_level <= 2)
                    and (
                        requested_category is None
                        or dish_category(dish.name) == requested_category
                    )
                    and (
                        not requested_dish_terms
                        or any(
                            term in dish.name.lower()
                            for term in requested_dish_terms
                        )
                    )
                    and (
                        not highly_rated
                        or dish.rating >= 4.5
                        or restaurant.rating >= 4.5
                    )
                )

            if dishes:
                ranked_dishes = rank_dishes(
                    dishes=dishes,
                    restaurant=restaurant,
                    diet=request.profile.diet,
                    allergens=request.profile.allergens,
                    max_price=max_price,
                    query=effective_lowered,
                    cuisine=requested_cuisine,
                    category=requested_category,
                    spicy=spicy,
                    mild=mild,
                )
                if not ranked_dishes:
                    continue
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
                        image_url=restaurant_image_url(restaurant.id),
                        dishes=[
                            SanitizedDishResponse.model_validate(
                                ranked.dish.model_dump()
                            ).model_copy(
                                update={
                                    "recommendation_explanation": list(
                                        ranked.reasons
                                    )
                                }
                            )
                            for ranked in ranked_dishes
                        ],
                    )
                )

        context.last_dish_ids = [
            dish.id
            for card in restaurant_cards
            for dish in card.dishes
        ]
        context.last_restaurant_ids = [
            card.id
            for card in restaurant_cards
        ]
        context.last_cuisine = (
            requested_cuisine
            if requested_cuisine is not None
            else context.last_cuisine
        )
        context.last_max_price = max_price
        context.last_spicy = spicy
        context.last_mild = mild
        self._save_conversation_context(context)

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

    def _get_conversation_context(
        self,
        session_id: str,
    ) -> AgentConversation:
        query = self.db.query(AgentConversation).filter(
            AgentConversation.session_id == session_id
        )
        if self.user_id is None:
            query = query.filter(AgentConversation.user_id.is_(None))
        else:
            query = query.filter(AgentConversation.user_id == self.user_id)
        context = query.first()
        if context is None:
            context = AgentConversation(
                session_id=session_id,
                user_id=self.user_id,
                last_dish_ids=[],
                last_restaurant_ids=[],
                last_cuisine=None,
                last_max_price=None,
                last_spicy=False,
                last_mild=False,
                last_cart_dish_id=None,
            )
            self.db.add(context)
            self.db.flush()
        return context

    def _save_conversation_context(
        self,
        context: AgentConversation,
    ) -> None:
        self.db.commit()

    def _add_dish_by_id(
        self,
        request: AgentTurnRequest,
        dish_id: str,
        restaurant_cards: list[SanitizedRestaurantCard],
        blocked_injections: list[dict[str, object]],
        policy_decisions: list[dict[str, object]],
        tool_calls: list[dict[str, object]],
        eta_breakdown: dict[str, object],
    ) -> AgentTurnResponse:
        cart = self.tools.get_cart(session_id=request.session_id)
        target_restaurant = self._restaurant_for_dish(dish_id)
        dish = self.db.get(Dish, dish_id)
        if dish is not None and not self._dish_allowed(dish, request.profile):
            return self._finish(
                request.session_id,
                "That dish conflicts with your diet or allergen profile.",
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
        context = self._get_conversation_context(request.session_id)
        context.last_cart_dish_id = dish_id
        self._save_conversation_context(context)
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

    def _restaurant_for_dish(self, dish_id: str) -> Restaurant | None:
        dish = self.db.get(Dish, dish_id)
        if dish is None:
            return None
        return self.db.get(Restaurant, dish.restaurant_id)

    @staticmethod
    def _requested_cuisine(lowered: str) -> str | None:
        cuisines = (
            ("south indian", "South Indian"),
            ("dosa", "South Indian"),
            ("idli", "South Indian"),
            ("vada", "South Indian"),
            ("north indian", "North Indian"),
            ("street food", "Street Food"),
            ("chaat", "Street Food"),
            ("pav bhaji", "Street Food"),
            ("biryani", "Biryani"),
            ("chinese", "Chinese"),
            ("chilli paneer", "Chinese"),
            ("noodles", "Chinese"),
            ("seafood", "Seafood"),
            ("prawn", "Seafood"),
            ("fish", "Seafood"),
            ("dessert", "Desserts"),
            ("brownie", "Desserts"),
            ("rasmalai", "Desserts"),
            ("healthy", "Healthy"),
        )
        for phrase, cuisine in cuisines:
            if phrase in lowered:
                return cuisine
        return None

    @staticmethod
    def _requested_category(lowered: str) -> str | None:
        categories = (
            ("dessert", "Desserts"),
            ("brownie", "Desserts"),
            ("custard", "Desserts"),
            ("rasmalai", "Desserts"),
            ("beverage", "Beverages"),
            ("juice", "Beverages"),
            ("coffee", "Beverages"),
            ("tea", "Beverages"),
            ("lassi", "Beverages"),
            ("biryani", "Rice & Biryani"),
            ("rice", "Rice & Biryani"),
            ("south indian", "South Indian"),
            ("dosa", "South Indian"),
            ("idli", "South Indian"),
            ("chinese", "Chinese"),
            ("noodles", "Chinese"),
            ("street food", "Street Food & Chaat"),
            ("chaat", "Street Food & Chaat"),
        )
        for phrase, category in categories:
            if phrase in lowered:
                return category
        return None

    @staticmethod
    def _requested_dish_terms(lowered: str) -> tuple[str, ...]:
        known_terms = (
            "biryani",
            "paneer",
            "dosa",
            "idli",
            "vada",
            "paratha",
            "pav",
            "puri",
            "chicken",
            "mutton",
            "fish",
            "prawn",
            "crab",
            "noodles",
            "manchurian",
            "brownie",
            "custard",
            "rasmalai",
            "chikki",
        )
        excluded_words = {
            "food",
            "meal",
            "meals",
            "restaurant",
            "restaurants",
            "something",
            "spicy",
            "vegetarian",
            "veg",
            "cheap",
            "cheaper",
            "budget",
            "friendly",
            "best",
            "find",
            "show",
            "recommend",
            "under",
            "without",
            "peanuts",
        }
        terms = [
            term
            for term in known_terms
            if term in lowered
        ]
        return tuple(dict.fromkeys(terms))

    @staticmethod
    def _requested_max_price(lowered: str) -> float | None:
        match = re.search(
            r"(?:under|below|less than|up to)\s*(?:₹|rs\.?\s*)?"
            r"(\d+(?:\.\d+)?)",
            lowered,
        )
        return float(match.group(1)) if match else None

    @staticmethod
    def _dish_allowed(dish: Dish, profile: AgentProfile) -> bool:
        if profile.diet == "jain":
            diet_safe = dish.veg_type == "veg" and dish.jain_friendly
        elif profile.diet == "veg":
            diet_safe = dish.veg_type == "veg"
        elif profile.diet == "eggetarian":
            diet_safe = dish.veg_type in {"veg", "egg"}
        else:
            diet_safe = dish.veg_type == "nonveg"
        forbidden = {item.lower() for item in profile.allergens}
        allergen_safe = not forbidden.intersection(
            item.lower() for item in dish.allergens
        )
        return diet_safe and allergen_safe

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


def run_turn(
    db: Session,
    request: AgentTurnRequest,
    user_id: str | None = None,
) -> AgentTurnResponse:
    return AgentRunner(db, user_id=user_id).run_turn(request)
