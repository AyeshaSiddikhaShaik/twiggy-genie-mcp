import csv
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import CartItem, Dish, Restaurant
from app.assets import (
    ASSET_DIR,
    dish_category,
    dish_image_url,
    restaurant_image_url,
)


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


def test_dish_restaurant_assignments_match_authoritative_csv() -> None:
    with (DATA_DIR / "dishes.csv").open(
        encoding="utf-8",
        newline="",
    ) as dishes_csv:
        csv_records = list(csv.DictReader(dishes_csv))
    json_records = json.loads(
        (DATA_DIR / "dishes.json").read_text(encoding="utf-8")
    )
    csv_by_id = {record["id"]: record for record in csv_records}
    json_by_id = {record["id"]: record for record in json_records}
    csv_assignments = {
        record["id"]: record["restaurant_id"] for record in csv_records
    }
    json_assignments = {
        record["id"]: record["restaurant_id"] for record in json_records
    }

    assert len(csv_assignments) == len(json_assignments) == 3000
    assert csv_assignments == json_assignments
    assert csv_assignments["D0001"] == "R001"
    for first_id, second_id in (("D0763", "D0774"), ("D2284", "D2286")):
        assert {
            key: value
            for key, value in csv_by_id[first_id].items()
            if key != "id"
        } == {
            key: value
            for key, value in csv_by_id[second_id].items()
            if key != "id"
        }
        assert {
            key: value
            for key, value in json_by_id[first_id].items()
            if key != "id"
        } == {
            key: value
            for key, value in json_by_id[second_id].items()
            if key != "id"
        }


def test_restaurant_names_and_cuisines_match_authoritative_csv() -> None:
    with (DATA_DIR / "restaurants.csv").open(
        encoding="utf-8",
        newline="",
    ) as restaurants_csv:
        csv_records = list(csv.DictReader(restaurants_csv))
    json_records = json.loads(
        (DATA_DIR / "restaurants.json").read_text(encoding="utf-8")
    )
    csv_labels = {
        record["id"]: (record["name"], record["cuisine"])
        for record in csv_records
    }
    json_labels = {
        record["id"]: (record["name"], record["cuisine"])
        for record in json_records
    }

    assert len(csv_labels) == len(json_labels) == 120
    assert csv_labels == json_labels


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
    with SessionLocal() as db:
        dish = db.get(Dish, "D0001")
        cart_item = (
            db.query(CartItem)
            .filter(CartItem.session_id == "test-cart")
            .one()
        )
        assert dish is not None
        assert dish.restaurant_id == "R001"
        assert cart_item.restaurant_id == dish.restaurant_id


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


def test_legacy_order_rejects_blank_address_and_stale_relationship(
    client: TestClient,
) -> None:
    blank_session = "test-blank-address"
    client.delete(f"/cart/{blank_session}")
    assert client.post(
        "/cart/add",
        json={
            "session_id": blank_session,
            "dish_id": "D0001",
            "quantity": 1,
        },
    ).status_code == 200
    blank = client.post(
        "/orders",
        json={
            "session_id": blank_session,
            "delivery_address": "   ",
            "user_lat": 13.04221,
            "user_lng": 77.61355,
            "confirmed": True,
        },
    )
    assert blank.status_code == 409
    assert "delivery address" in blank.json()["detail"].lower()

    stale_session = "test-stale-cart"
    client.delete(f"/cart/{stale_session}")
    assert client.post(
        "/cart/add",
        json={
            "session_id": stale_session,
            "dish_id": "D0001",
            "quantity": 1,
        },
    ).status_code == 200
    with SessionLocal() as db:
        row = (
            db.query(CartItem)
            .filter(CartItem.session_id == stale_session)
            .one()
        )
        row.restaurant_id = "R007"
        db.commit()
    stale = client.post(
        "/orders",
        json={
            "session_id": stale_session,
            "delivery_address": "Test address",
            "user_lat": 13.04221,
            "user_lng": 77.61355,
            "confirmed": True,
        },
    )
    assert stale.status_code == 409
    assert "historical dish/restaurant mismatch" in stale.json()["detail"].lower()


def test_restaurant_and_dish_images_are_mapped(client: TestClient) -> None:
    chaat = client.get("/restaurants/R001")
    biryani = client.get("/restaurants/R031")
    mysore = client.get("/restaurants/R001/menu")

    assert chaat.status_code == 200
    assert chaat.json()["image_url"] == (
        "/restaurant-assets/Chaat Hub Indian Street-Food Restaurant.png"
    )
    assert biryani.status_code == 200
    assert biryani.json()["image_url"] == (
        "/restaurant-assets/biryani express 31 Restuarant.webp"
    )
    assert mysore.status_code == 200
    dish = next(
        item for item in mysore.json()["dishes"]
        if item["name"] == "Mysore Masala Dosa"
    )
    assert dish["image_url"] == (
        "/restaurant-assets/Mysore Masala Dosa.webp"
    )
    assert dish["category"] == "South Indian"


def test_asset_route_supports_webp_and_png(client: TestClient) -> None:
    webp = client.get(
        "/restaurant-assets/Mysore%20Masala%20Dosa.webp"
    )
    png = client.get(
        "/restaurant-assets/"
        "Chaat%20Hub%20Indian%20Street-Food%20Restaurant.png"
    )
    missing = client.get("/restaurant-assets/not-a-real-image.webp")

    assert webp.status_code == 200
    assert webp.headers["content-type"].startswith("image/")
    assert png.status_code == 200
    assert png.headers["content-type"].startswith("image/")
    assert missing.status_code == 404


def test_exact_duplicate_dishes_are_removed_from_menu_only(
    client: TestClient,
) -> None:
    data_records = json.loads(
        (DATA_DIR / "dishes.json").read_text(encoding="utf-8")
    )
    dishes_by_id = {record["id"]: record for record in data_records}
    for first_id, second_id in (("D0763", "D0774"), ("D2284", "D2286")):
        first = {
            key: value
            for key, value in dishes_by_id[first_id].items()
            if key != "id"
        }
        second = {
            key: value
            for key, value in dishes_by_id[second_id].items()
            if key != "id"
        }
        assert first == second

    assert dishes_by_id["D0003"]["name"] == dishes_by_id["D0004"]["name"]
    assert dishes_by_id["D0003"] != dishes_by_id["D0004"]

    r031 = client.get("/restaurants/R031/menu")
    r092 = client.get("/restaurants/R092/menu")
    r001 = client.get("/restaurants/R001/menu")
    assert r031.status_code == 200
    assert r092.status_code == 200
    assert r001.status_code == 200
    assert sum(
        1 for dish in r031.json()["dishes"]
        if dish["id"] in {"D0763", "D0774"}
    ) == 1
    assert sum(
        1 for dish in r092.json()["dishes"]
        if dish["id"] in {"D2284", "D2286"}
    ) == 1
    assert {"D0003", "D0004"} <= {
        dish["id"] for dish in r001.json()["dishes"]
    }


def test_asset_helpers_cover_variants_without_fuzzy_mapping() -> None:
    assert restaurant_image_url("R001") is not None
    assert restaurant_image_url("R999") is None
    assert dish_image_url("Masala Dosa") is not None
    assert dish_image_url("Masala Dosa (Large)") is not None
    assert dish_image_url("Dal Makhani") is not None
    assert dish_image_url("Completely Unrelated Dish") is None
    assert dish_category("Mysore Masala Dosa") == "South Indian"
    assert dish_category("Veg Manchurian (Combo)") == "Combos"


def test_production_vercel_origin_is_allowed(client: TestClient) -> None:
    response = client.options(
        "/api/auth/me",
        headers={
            "Origin": "https://twiggy-genie-mcp-nu.vercel.app",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == (
        "https://twiggy-genie-mcp-nu.vercel.app"
    )
