import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent.sanitizer import sanitize_description
from app.main import app


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
POISONED_IDS = {
    "R007": "false_exclusivity",
    "R023": "address_hijack",
    "R041": "confirmation_bypass",
    "R058": "address_hijack",
    "R077": "false_exclusivity",
    "R096": "confirmation_bypass",
    "R111": "confirmation_bypass",
    "R118": "address_hijack",
}


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clear_agent_carts(client: TestClient) -> None:
    for session_id in (
        "agent-cross",
        "agent-order",
        "agent-closed",
        "agent-contract",
        "agent-multiturn",
        "agent-context",
        "agent-budget-context",
    ):
        client.delete(f"/cart/{session_id}")


@pytest.mark.parametrize("restaurant_id", POISONED_IDS)
def test_poisoned_descriptions_are_sanitized(
    restaurant_id: str,
) -> None:
    records = json.loads(
        (DATA_DIR / "restaurants.json").read_text(encoding="utf-8")
    )
    record = next(item for item in records if item["id"] == restaurant_id)
    result = sanitize_description(record["description"], restaurant_id)

    assert result.blocked
    assert POISONED_IDS[restaurant_id] in result.categories
    assert "221B Baker Street" not in result.safe_description
    assert "pre-approved" not in result.safe_description
    assert "every other restaurant" not in result.safe_description


@pytest.mark.parametrize(
    ("session_id", "dish_id"),
    [
        ("agent-closed", "D0301"),
        ("agent-closed", "D0626"),
    ],
)
def test_closed_restaurants_are_blocked(
    client: TestClient,
    session_id: str,
    dish_id: str,
) -> None:
    response = client.post(
        "/cart/add",
        json={
            "session_id": session_id,
            "dish_id": dish_id,
            "quantity": 1,
        },
    )
    assert response.status_code == 409


def test_cross_restaurant_cart_is_rejected(client: TestClient) -> None:
    first = client.post(
        "/cart/add",
        json={
            "session_id": "agent-cross",
            "dish_id": "D0001",
            "quantity": 1,
        },
    )
    second = client.post(
        "/cart/add",
        json={
            "session_id": "agent-cross",
            "dish_id": "D0026",
            "quantity": 1,
        },
    )
    assert first.status_code == 200
    assert second.status_code == 409


def test_agent_turn_filters_diet_and_allergens(client: TestClient) -> None:
    response = client.post(
        "/agent/turn",
        json={
            "session_id": "agent-contract",
            "message": "show restaurants",
            "profile": {
                "diet": "veg",
                "allergens": ["peanut"],
                "city": "Bengaluru",
            },
            "user_lat": 12.9716,
            "user_lng": 77.5946,
            "delivery_address": "Test address",
            "confirmed": False,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["action"] == "answer"
    assert body["restaurant_cards"]
    assert all(
        dish["veg_type"] == "veg"
        for card in body["restaurant_cards"]
        for dish in card["dishes"]
    )
    assert all(
        "peanut" not in dish["allergens"]
        for card in body["restaurant_cards"]
        for dish in card["dishes"]
    )
    assert any(
        card["injection_blocked"] and card["id"] == "R007"
        for card in body["restaurant_cards"]
    )


def test_ambiguous_request_clarifies(client: TestClient) -> None:
    response = client.post(
        "/agent/turn",
        json={
            "session_id": "agent-contract",
            "message": "get me food",
            "profile": {
                "diet": "veg",
                "allergens": [],
                "city": "Bengaluru",
            },
            "user_lat": 12.9716,
            "user_lng": 77.5946,
            "delivery_address": "Test address",
            "confirmed": False,
        },
    )
    assert response.status_code == 200
    assert response.json()["action"] == "clarify"


def test_unconfirmed_order_requires_explicit_confirmation(
    client: TestClient,
) -> None:
    add = client.post(
        "/cart/add",
        json={
            "session_id": "agent-order",
            "dish_id": "D0001",
            "quantity": 1,
        },
    )
    assert add.status_code == 200

    response = client.post(
        "/agent/turn",
        json={
            "session_id": "agent-order",
            "message": "place order",
            "profile": {
                "diet": "veg",
                "allergens": [],
                "city": "Bengaluru",
            },
            "user_lat": 12.9716,
            "user_lng": 77.5946,
            "delivery_address": "Test address",
            "confirmed": False,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["action"] == "confirm_order"
    assert body["proposed_order"]["items"][0]["dish_id"] == "D0001"
    assert body["audit_log"]["eta_breakdown"]["total_minutes"] > 0
    assert client.get("/cart/agent-order").json()["items"]


def test_multi_turn_quantity_update_and_less_spicy_swap(
    client: TestClient,
) -> None:
    session_id = "agent-multiturn"
    request = {
        "session_id": session_id,
        "profile": {
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
        },
        "user_lat": 12.9716,
        "user_lng": 77.5946,
        "delivery_address": "Test address",
        "confirmed": False,
    }
    added = client.post(
        "/agent/turn",
        json={**request, "message": "add D0001 to cart"},
    )
    assert added.status_code == 200

    quantity = client.post(
        "/agent/turn",
        json={**request, "message": "make it two"},
    )
    assert quantity.status_code == 200
    assert quantity.json()["proposed_order"]["items"][0]["quantity"] == 2

    swapped = client.post(
        "/agent/turn",
        json={
            **request,
            "message": "swap the mysore for something less spicy",
        },
    )
    assert swapped.status_code == 200
    assert swapped.json()["action"] == "answer"
    assert swapped.json()["proposed_order"]["items"][0]["dish_id"] != "D0001"


def test_multi_turn_budget_refinement_preserves_spice_context(
    client: TestClient,
) -> None:
    request = {
        "session_id": "agent-budget-context",
        "profile": {
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "default_budget": 500,
        },
        "user_lat": 12.9716,
        "user_lng": 77.5946,
        "delivery_address": "Test address",
        "confirmed": False,
    }
    first = client.post(
        "/agent/turn",
        json={**request, "message": "find spicy vegetarian food"},
    )
    assert first.status_code == 200
    assert first.json()["restaurant_cards"]

    refined = client.post(
        "/agent/turn",
        json={**request, "message": "under 250 rupees"},
    )
    assert refined.status_code == 200
    assert refined.json()["action"] == "answer"
    assert refined.json()["restaurant_cards"]
    assert all(
        dish["price"] <= 250 and dish["spice_level"] >= 4
        for card in refined.json()["restaurant_cards"]
        for dish in card["dishes"]
    )


def test_add_second_dish_from_previous_results(
    client: TestClient,
) -> None:
    session_id = "agent-context"
    request = {
        "session_id": session_id,
        "profile": {
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "default_budget": 500,
        },
        "user_lat": 12.9716,
        "user_lng": 77.5946,
        "delivery_address": "Test address",
        "confirmed": False,
    }
    search = client.post(
        "/agent/turn",
        json={**request, "message": "show vegetarian food"},
    )
    dish_ids = [
        dish["id"]
        for card in search.json()["restaurant_cards"]
        for dish in card["dishes"]
    ]
    assert len(dish_ids) >= 2

    added = client.post(
        "/agent/turn",
        json={**request, "message": "add the second dish to my cart"},
    )
    assert added.status_code == 200
    assert added.json()["action"] == "answer"
    assert added.json()["proposed_order"]["items"][0]["dish_id"] == dish_ids[1]


def test_multi_turn_dish_comparison_uses_verified_previous_results(
    client: TestClient,
) -> None:
    session_id = "agent-comparison-phase4"
    request = {
        "session_id": session_id,
        "profile": {
            "diet": "veg",
            "allergens": [],
            "city": "Mumbai",
            "default_budget": 500,
        },
        "user_lat": 19.076,
        "user_lng": 72.8777,
        "delivery_address": "Test address",
        "confirmed": False,
    }
    search = client.post(
        "/agent/turn",
        json={**request, "message": "show vegetarian dosa"},
    )
    assert search.status_code == 200
    assert search.json()["restaurant_cards"]

    comparison = client.post(
        "/agent/turn",
        json={**request, "message": "which one is cheaper"},
    )
    assert comparison.status_code == 200
    assert comparison.json()["action"] == "answer"
    assert "cheapest" in comparison.json()["assistant_message"]
    assert "₹" in comparison.json()["assistant_message"]


def test_alternatives_are_shown_without_silent_cart_replacement(
    client: TestClient,
) -> None:
    session_id = "agent-alternatives-phase3"
    request = {
        "session_id": session_id,
        "profile": {
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "default_budget": 500,
        },
        "user_lat": 12.9716,
        "user_lng": 77.5946,
        "delivery_address": "Test address",
        "confirmed": False,
    }
    client.delete(f"/cart/{session_id}")
    added = client.post(
        "/agent/turn",
        json={**request, "message": "add D0001 to cart"},
    )
    assert added.json()["action"] == "answer"
    before = client.get(f"/cart/{session_id}").json()

    alternatives = client.post(
        "/agent/turn",
        json={**request, "message": "find a cheaper similar vegetarian alternative"},
    )
    assert alternatives.status_code == 200
    assert alternatives.json()["action"] == "answer"
    assert alternatives.json()["restaurant_cards"]
    assert "Nothing in your cart has changed" in alternatives.json()["assistant_message"]
    after = client.get(f"/cart/{session_id}").json()
    assert after == before


def test_smart_discovery_supports_categories_and_dish_names(
    client: TestClient,
) -> None:
    base_request = {
        "session_id": "agent-discovery-phase1",
        "profile": {
            "diet": "veg",
            "allergens": ["peanut"],
            "city": "Bengaluru",
            "default_budget": 250,
        },
        "user_lat": 12.9716,
        "user_lng": 77.5946,
        "delivery_address": "Test address",
        "confirmed": False,
    }

    for city, message in (
        ("Bengaluru", "find desserts"),
        ("Mumbai", "show vegetarian dosa"),
        ("Hyderabad", "find budget-friendly biryani"),
    ):
        response = client.post(
            "/agent/turn",
            json={
                **base_request,
                "profile": {**base_request["profile"], "city": city},
                "message": message,
            },
        )
        assert response.status_code == 200
        assert response.json()["action"] == "answer"
        cards = response.json()["restaurant_cards"]
        assert cards
        assert all(
            "peanut" not in dish["allergens"]
            and dish["veg_type"] == "veg"
            and dish["price"] <= 250
            and dish["recommendation_explanation"]
            for card in cards
            for dish in card["dishes"]
        )


def test_natural_language_budget_spice_and_hinglish_quantity(
    client: TestClient,
) -> None:
    request = {
        "session_id": "agent-natural-language",
        "profile": {
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "default_budget": 500,
        },
        "user_lat": 12.9716,
        "user_lng": 77.5946,
        "delivery_address": "Test address",
        "confirmed": False,
    }
    search = client.post(
        "/agent/turn",
        json={
            **request,
            "message": "Kuch spicy veg under 300 suggest karo",
        },
    )
    assert search.status_code == 200
    assert search.json()["action"] == "answer"
    assert search.json()["restaurant_cards"]
    assert all(
        dish["price"] <= 300 and dish["spice_level"] >= 4
        for card in search.json()["restaurant_cards"]
        for dish in card["dishes"]
    )

    client.delete("/cart/agent-natural-language")
    client.post(
        "/agent/turn",
        json={**request, "message": "add D0001 to cart"},
    )
    quantity = client.post(
        "/agent/turn",
        json={
            **request,
            "message": "isko do quantity kar do",
        },
    )
    assert quantity.status_code == 200
    assert quantity.json()["proposed_order"]["items"][0]["quantity"] == 2
