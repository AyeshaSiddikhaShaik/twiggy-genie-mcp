import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Dish, Restaurant


DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clear_test_carts(client: TestClient) -> None:
    for session_id in ("test-cart", "test-order", "test-closed"):
        client.delete(f"/cart/{session_id}")


def test_seeding_counts_and_exact_ids() -> None:
    restaurant_records = json.loads(
        (DATA_DIR / "restaurants.json").read_text(encoding="utf-8")
    )
    dish_records = json.loads(
        (DATA_DIR / "dishes.json").read_text(encoding="utf-8")
    )

    with SessionLocal() as db:
        assert db.query(Restaurant).count() == len(restaurant_records)
        assert db.query(Dish).count() == len(dish_records)
        assert db.get(Restaurant, "R001") is not None
        assert db.get(Dish, "D0001") is not None


def test_health_returns_seed_counts(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "restaurants": 120,
        "dishes": 3000,
    }


def test_menu_filters_jain_and_allergens(client: TestClient) -> None:
    response = client.get(
        "/restaurants/R001/menu",
        params={
            "jain_friendly": "true",
            "exclude_allergens": "gluten",
        },
    )

    assert response.status_code == 200
    menu = response.json()
    assert menu["restaurant"]["id"] == "R001"
    assert menu["dishes"]
    assert all(dish["jain_friendly"] for dish in menu["dishes"])
    assert all(
        "gluten" not in dish["allergens"]
        for dish in menu["dishes"]
    )


def test_add_to_cart_succeeds(client: TestClient) -> None:
    response = client.post(
        "/cart/add",
        json={
            "session_id": "test-cart",
            "dish_id": "D0001",
            "quantity": 1,
        },
    )

    assert response.status_code == 200
    cart = response.json()
    assert cart["restaurant"]["id"] == "R001"
    assert cart["items"][0]["dish_id"] == "D0001"
    assert cart["subtotal"] == 343


def test_closed_restaurant_cannot_be_added(client: TestClient) -> None:
    response = client.post(
        "/cart/add",
        json={
            "session_id": "test-closed",
            "dish_id": "D0301",
            "quantity": 1,
        },
    )

    assert response.status_code in (400, 409)
    assert response.json()["detail"] == (
        "Restaurant is currently closed and cannot accept orders"
    )


def test_order_requires_confirmation_and_computes_totals(
    client: TestClient,
) -> None:
    add_response = client.post(
        "/cart/add",
        json={
            "session_id": "test-order",
            "dish_id": "D0001",
            "quantity": 1,
        },
    )
    assert add_response.status_code == 200

    unconfirmed_response = client.post(
        "/orders",
        json={
            "session_id": "test-order",
            "delivery_address": "Test address",
            "user_lat": 13.04221,
            "user_lng": 77.61355,
            "confirmed": False,
        },
    )
    assert unconfirmed_response.status_code == 409

    confirmed_response = client.post(
        "/orders",
        json={
            "session_id": "test-order",
            "delivery_address": "Test address",
            "user_lat": 13.04221,
            "user_lng": 77.61355,
            "confirmed": True,
        },
    )
    assert confirmed_response.status_code == 200
    order = confirmed_response.json()
    assert order["total_price"] == 343
    assert order["eta_minutes"] == 15
    assert order["items"][0]["dish_id"] == "D0001"

    cart_response = client.get("/cart/test-order")
    assert cart_response.status_code == 200
    assert cart_response.json()["items"] == []
