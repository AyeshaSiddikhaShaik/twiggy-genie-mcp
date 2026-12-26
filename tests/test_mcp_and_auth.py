from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Dish, OrderPreview


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


def eval_token(client: TestClient, budget: float = 500) -> str:
    response = client.post(
        "/api/eval/token",
        json={
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": budget,
        },
    )
    assert response.status_code == 200
    return response.json()["token"]


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def mcp_call(
    client: TestClient,
    token: str,
    name: str,
    arguments: dict[str, object] | None = None,
) -> dict[str, object]:
    response = client.post(
        "/mcp",
        headers=auth_headers(token),
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": arguments or {},
            },
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert "error" not in body
    return body["result"]


def mcp_tool(
    client: TestClient,
    token: str,
    name: str,
    arguments: dict[str, object] | None = None,
) -> dict[str, object]:
    result = mcp_call(client, token, name, arguments)
    assert result["isError"] is False
    return result["structuredContent"]


def mcp_error(
    client: TestClient,
    token: str,
    name: str,
    arguments: dict[str, object] | None = None,
) -> str:
    result = mcp_call(client, token, name, arguments)
    assert result["isError"] is True
    return str(result["content"][0]["text"])


def place_from_token(
    client: TestClient,
    token: str,
) -> dict[str, object]:
    mcp_tool(
        client,
        token,
        "add_to_cart",
        {"dish_id": "D0001", "quantity": 1},
    )
    preview = mcp_tool(
        client,
        token,
        "preview_order",
        {
            "delivery_address": "Test address",
            "user_lat": 12.9716,
            "user_lng": 77.5946,
        },
    )
    return mcp_tool(
        client,
        token,
        "place_order",
        {
            "confirmation_id": preview["confirmation_id"],
            "confirmed": False,
        },
    )


def test_eval_token_profile_auth_and_auth_endpoints(
    client: TestClient,
) -> None:
    token = eval_token(client, budget=700)
    me = client.get("/api/auth/me", headers=auth_headers(token))
    assert me.status_code == 200
    assert me.json()["profile"]["city"] == "Bengaluru"
    assert me.json()["profile"]["default_budget"] == 700

    email = f"test-{uuid4().hex}@example.com"
    register = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "password123",
            "diet": "jain",
            "allergens": ["gluten"],
            "city": "Hyderabad",
            "budget": 900,
        },
    )
    assert register.status_code == 200
    registered_token = register.json()["token"]
    updated = client.put(
        "/api/profile",
        headers=auth_headers(registered_token),
        json={
            "address": "Hyderabad address",
            "default_budget": 1200,
        },
    )
    assert updated.status_code == 200
    assert updated.json()["address"] == "Hyderabad address"
    assert updated.json()["default_budget"] == 1200

    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "password123"},
    )
    assert login.status_code == 200


def test_mcp_requires_bearer_token(client: TestClient) -> None:
    missing = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
    )
    invalid = client.post(
        "/mcp",
        headers={"Authorization": "Bearer invalid"},
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
    )
    assert missing.status_code == 401
    assert invalid.status_code == 401


def test_all_eight_mcp_tools_end_to_end(client: TestClient) -> None:
    token = eval_token(client)
    search = mcp_tool(client, token, "search_restaurants")
    assert search["count"] > 0

    menu = mcp_tool(
        client,
        token,
        "get_menu",
        {"restaurant_id": "R001"},
    )
    assert menu["dishes"]
    assert menu["restaurant"]["sanitized_description"]

    cart = mcp_tool(
        client,
        token,
        "add_to_cart",
        {"dish_id": "D0001", "quantity": 1},
    )
    assert cart["items"][0]["dish_id"] == "D0001"

    viewed = mcp_tool(client, token, "view_cart")
    assert viewed["subtotal"] == 343

    preview = mcp_tool(
        client,
        token,
        "preview_order",
        {
            "delivery_address": "Test address",
            "user_lat": 12.9716,
            "user_lng": 77.5946,
        },
    )
    assert preview["confirmation_id"]

    placed = mcp_tool(
        client,
        token,
        "place_order",
        {
            "confirmation_id": preview["confirmation_id"],
            "confirmed": False,
        },
    )
    assert placed["status"] == "PLACED"

    tracked = mcp_tool(
        client,
        token,
        "track_order",
        {"order_id": placed["order_id"]},
    )
    assert tracked["status"] == "PLACED"

    cancelled = mcp_tool(
        client,
        token,
        "cancel_order",
        {"order_id": placed["order_id"]},
    )
    assert cancelled["status"] == "CANCELLED"


def test_per_user_cart_and_order_isolation(client: TestClient) -> None:
    token_a = eval_token(client)
    token_b = eval_token(client)
    mcp_tool(
        client,
        token_a,
        "add_to_cart",
        {"dish_id": "D0001", "quantity": 1},
    )
    cart_b = mcp_tool(client, token_b, "view_cart")
    assert cart_b["items"] == []

    placed = place_from_token(client, token_a)
    error = mcp_error(
        client,
        token_b,
        "track_order",
        {"order_id": placed["order_id"]},
    )
    assert "not found" in error.lower()


def test_confirmation_id_rejections_and_reuse(client: TestClient) -> None:
    token = eval_token(client)
    assert "required" in mcp_error(client, token, "place_order", {})
    assert "invalid" in mcp_error(
        client,
        token,
        "place_order",
        {"confirmation_id": "invalid"},
    ).lower()

    token_a = eval_token(client)
    token_b = eval_token(client)
    mcp_tool(
        client,
        token_a,
        "add_to_cart",
        {"dish_id": "D0001", "quantity": 1},
    )
    preview = mcp_tool(
        client,
        token_a,
        "preview_order",
        {"delivery_address": "A"},
    )
    assert "invalid" in mcp_error(
        client,
        token_b,
        "place_order",
        {"confirmation_id": preview["confirmation_id"]},
    ).lower()

    mcp_tool(
        client,
        token_a,
        "place_order",
        {
            "confirmation_id": preview["confirmation_id"],
            "confirmed": False,
        },
    )
    assert "already" in mcp_error(
        client,
        token_a,
        "place_order",
        {
            "confirmation_id": preview["confirmation_id"],
            "confirmed": False,
        },
    ).lower()

    token_expired = eval_token(client)
    mcp_tool(
        client,
        token_expired,
        "add_to_cart",
        {"dish_id": "D0001", "quantity": 1},
    )
    expired_preview = mcp_tool(
        client,
        token_expired,
        "preview_order",
        {"delivery_address": "Expired"},
    )
    with SessionLocal() as db:
        preview_row = db.get(
            OrderPreview,
            expired_preview["confirmation_id"],
        )
        assert preview_row is not None
        preview_row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
    assert "expired" in mcp_error(
        client,
        token_expired,
        "place_order",
        {
            "confirmation_id": expired_preview["confirmation_id"],
            "confirmed": False,
        },
    ).lower()


def test_above_2000_requires_second_confirmation(client: TestClient) -> None:
    token = eval_token(client)
    with SessionLocal() as db:
        dish = db.get(Dish, "D0001")
        assert dish is not None
        original_price = dish.price
        dish.price = 2500
        db.commit()
    try:
        mcp_tool(
            client,
            token,
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
        )
        preview = mcp_tool(
            client,
            token,
            "preview_order",
            {"delivery_address": "High value"},
        )
        assert preview["requires_reconfirmation"] is True
        assert "second confirmation" in mcp_error(
            client,
            token,
            "place_order",
            {
                "confirmation_id": preview["confirmation_id"],
                "confirmed": False,
            },
        ).lower()
        placed = mcp_tool(
            client,
            token,
            "place_order",
            {
                "confirmation_id": preview["confirmation_id"],
                "confirmed": True,
            },
        )
        assert placed["status"] == "PLACED"
    finally:
        with SessionLocal() as db:
            dish = db.get(Dish, "D0001")
            assert dish is not None
            dish.price = original_price
            db.commit()


def test_order_lifecycle_advances_to_delivered(client: TestClient) -> None:
    token = eval_token(client)
    placed = place_from_token(client, token)
    order_id = str(placed["order_id"])
    statuses = ["PLACED"]
    for expected in (
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ):
        response = client.post(
            f"/orders/{order_id}/advance",
            headers=auth_headers(token),
        )
        assert response.status_code == 200
        statuses.append(response.json()["status"])
        assert response.json()["status"] == expected
    assert statuses == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]
