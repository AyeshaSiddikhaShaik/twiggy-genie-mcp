from datetime import UTC, datetime, timedelta
import hashlib
import smtplib
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from concurrent.futures import ThreadPoolExecutor

from app.database import SessionLocal
from app import main as main_module
from app.main import app
from app.mcp import MCP_TOOLS
from app.models import AuthToken, CartItem, Dish, OrderPreview, PasswordResetToken, User


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


def eval_token(
    client: TestClient,
    budget: float = 500,
    diet: str = "veg",
    allergens: list[str] | None = None,
) -> str:
    response = client.post(
        "/api/eval/token",
        json={
            "diet": diet,
            "allergens": allergens or [],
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
        json={"email": email.upper(), "password": "password123"},
    )
    assert login.status_code == 200
    restored = client.get(
        "/api/auth/me",
        headers=auth_headers(login.json()["token"]),
    )
    assert restored.status_code == 200
    assert restored.json()["email"] == email


def test_existing_account_login_rejects_wrong_password_and_expires_token(
    client: TestClient,
) -> None:
    email = f"existing-{uuid4().hex}@example.com"
    registered = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "current-password",
            "name": "Existing User",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert registered.status_code == 200

    wrong = client.post(
        "/api/auth/login",
        json={"email": email.upper(), "password": "wrong-password"},
    )
    assert wrong.status_code == 401

    login = client.post(
        "/api/auth/login",
        json={"email": email.upper(), "password": "current-password"},
    )
    assert login.status_code == 200
    token = login.json()["token"]

    with SessionLocal() as db:
        auth_token = db.get(AuthToken, hashlib.sha256(token.encode("utf-8")).hexdigest())
        assert auth_token is not None
        assert auth_token.expires_at is not None
        auth_token.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()

    expired = client.get(
        "/api/auth/me",
        headers=auth_headers(token),
    )
    assert expired.status_code == 401


def test_logout_revokes_access_token(client: TestClient) -> None:
    email = f"logout-{uuid4().hex}@example.com"
    registered = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "logout-password",
            "name": "Logout User",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert registered.status_code == 200
    token = registered.json()["token"]

    logout = client.post(
        "/api/auth/logout",
        headers=auth_headers(token),
    )
    assert logout.status_code == 200
    me = client.get(
        "/api/auth/me",
        headers=auth_headers(token),
    )
    assert me.status_code == 401


def test_legacy_no_expiry_token_receives_24_hour_expiration(
    client: TestClient,
) -> None:
    email = f"legacy-token-{uuid4().hex}@example.com"
    registered = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "legacy-password",
            "name": "Legacy Token",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert registered.status_code == 200
    token = registered.json()["token"]

    with SessionLocal() as db:
        auth_token = db.get(
            AuthToken,
            hashlib.sha256(token.encode("utf-8")).hexdigest(),
        )
        assert auth_token is not None
        auth_token.created_at = datetime.now(UTC)
        auth_token.expires_at = None
        db.commit()

    me = client.get(
        "/api/auth/me",
        headers=auth_headers(token),
    )
    assert me.status_code == 200

    with SessionLocal() as db:
        auth_token = db.get(
            AuthToken,
            hashlib.sha256(token.encode("utf-8")).hexdigest(),
        )
        assert auth_token is not None
        assert auth_token.expires_at is not None


def test_cart_rejects_historical_dish_restaurant_mismatch(
    client: TestClient,
) -> None:
    token = eval_token(client)
    with SessionLocal() as db:
        dish = db.get(Dish, "D0001")
        assert dish is not None
        dish.restaurant_id = "R007"
        db.commit()
    try:
        error = mcp_error(
            client,
            token,
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
        )
        assert "historical restaurant mismatch" in error.lower()
        cart = mcp_tool(client, token, "view_cart")
        assert cart["items"] == []
    finally:
        with SessionLocal() as db:
            dish = db.get(Dish, "D0001")
            assert dish is not None
            dish.restaurant_id = "R001"
            db.commit()


def test_existing_cart_mismatch_blocks_preview_and_preserves_cart(
    client: TestClient,
) -> None:
    token = eval_token(client)
    mcp_tool(
        client,
        token,
        "add_to_cart",
        {"dish_id": "D0001", "quantity": 1},
    )
    with SessionLocal() as db:
        row = db.query(CartItem).filter(
            CartItem.user_id.is_not(None)
        ).order_by(CartItem.id.desc()).first()
        assert row is not None
        row.restaurant_id = "R007"
        db.commit()
    try:
        error = mcp_error(
            client,
            token,
            "preview_order",
            {"delivery_address": "Safe address"},
        )
        assert "historical dish/restaurant mismatch" in error.lower()
        with SessionLocal() as db:
            assert db.query(CartItem).filter(
                CartItem.user_id.is_not(None)
            ).count() >= 1
    finally:
        with SessionLocal() as db:
            row = db.query(CartItem).filter(
                CartItem.user_id.is_not(None)
            ).order_by(CartItem.id.desc()).first()
            if row is not None:
                row.restaurant_id = "R001"
                db.commit()


def test_mcp_checkout_requires_delivery_address(client: TestClient) -> None:
    preview_tool = next(tool for tool in MCP_TOOLS if tool["name"] == "preview_order")
    address_schema = preview_tool["inputSchema"]["properties"]["delivery_address"]
    assert address_schema["minLength"] == 1
    assert address_schema["maxLength"] == 500
    assert "delivery_address" not in preview_tool["inputSchema"].get("required", [])

    token = eval_token(client)
    mcp_tool(client, token, "add_to_cart", {"dish_id": "D0001", "quantity": 1})

    missing_address = mcp_error(
        client,
        token,
        "preview_order",
        {"user_lat": 12.9716, "user_lng": 77.5946},
    )
    assert "delivery address is required" in missing_address.lower()
    long_address = mcp_error(
        client,
        token,
        "preview_order",
        {
            "delivery_address": "A" * 501,
            "user_lat": 12.9716,
            "user_lng": 77.5946,
        },
    )
    assert "500 characters or fewer" in long_address
    assert mcp_tool(
        client,
        token,
        "preview_order",
        {
            "delivery_address": "Test address",
            "user_lat": 12.9716,
            "user_lng": 77.5946,
        },
    )["confirmation_id"]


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


def test_mcp_invalid_arguments_return_is_error(
    client: TestClient,
) -> None:
    token = eval_token(client)
    result = mcp_call(
        client,
        token,
        "add_to_cart",
        {"dish_id": "D0001", "quantity": 0},
    )
    assert result["isError"] is True
    assert "Quantity must be at least 1" in result["content"][0]["text"]

    invalid_number = mcp_call(
        client,
        token,
        "search_restaurants",
        {"min_rating": "not-a-number"},
    )
    assert invalid_number["isError"] is True
    assert "Invalid tool argument" in invalid_number["content"][0]["text"]


def test_mcp_dish_discovery_filters_grounded_menu_data(
    client: TestClient,
) -> None:
    token = eval_token(client, diet="veg", allergens=["peanut"], budget=250)
    search = mcp_tool(
        client,
        token,
        "search_restaurants",
        {
            "query": "dosa",
            "category": "South Indian",
            "min_spice_level": 0,
            "max_price": 250,
            "city": "Mumbai",
        },
    )
    assert search["count"] > 0
    assert all(
        dish["veg_type"] == "veg"
        and float(dish["price"]) <= 250
        and "peanut" not in {str(item).lower() for item in dish["allergens"]}
        and dish["ranking_score"] >= 0
        and dish["recommendation_reasons"]
        for restaurant in search["restaurants"]
        for dish in restaurant["dishes"]
    )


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


def test_concurrent_place_order_calls_consume_confirmation_once(
    client: TestClient,
) -> None:
    token = eval_token(client)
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
        {"delivery_address": "Concurrent test"},
    )

    def place() -> dict[str, object]:
        response = client.post(
            "/mcp",
            headers=auth_headers(token),
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "place_order",
                    "arguments": {
                        "confirmation_id": preview["confirmation_id"],
                        "confirmed": False,
                    },
                },
            },
        )
        assert response.status_code == 200
        return response.json()["result"]

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: place(), range(2)))

    successes = [
        result
        for result in results
        if result["isError"] is False
    ]
    failures = [
        result
        for result in results
        if result["isError"] is True
    ]
    assert len(successes) == 1
    assert len(failures) == 1
    assert "already" in str(failures[0]["content"][0]["text"]).lower()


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


def test_authenticated_customer_api_cart_preview_and_history(
    client: TestClient,
) -> None:
    token = eval_token(client)
    headers = auth_headers(token)
    updated = client.put(
        "/api/profile",
        headers=headers,
        json={
            "name": "Customer One",
            "city": "Bengaluru",
            "address": "Customer address",
            "default_budget": 750,
        },
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Customer One"
    assert updated.json()["city"] == "Bengaluru"

    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert added.status_code == 200
    assert added.json()["items"][0]["dish_id"] == "D0001"

    preview = client.post(
        "/api/orders/preview",
        headers=headers,
        json={
            "delivery_address": "Customer address",
            "user_lat": 12.9716,
            "user_lng": 77.5946,
        },
    )
    assert preview.status_code == 200
    assert preview.json()["confirmation_id"]

    placed = client.post(
        "/api/orders/place",
        headers=headers,
        json={
            "confirmation_id": preview.json()["confirmation_id"],
            "confirmed": False,
        },
    )
    assert placed.status_code == 200
    assert placed.json()["status"] == "PLACED"

    history = client.get("/api/orders", headers=headers)
    assert history.status_code == 200
    assert history.json()[0]["id"] == placed.json()["order_id"]


def test_authenticated_agent_cart_is_user_isolated(client: TestClient) -> None:
    token_a = eval_token(client)
    token_b = eval_token(client)
    request = {
        "session_id": "shared-agent-session",
        "message": "add D0001 to cart",
        "profile": {
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
        },
        "user_lat": 12.9716,
        "user_lng": 77.5946,
        "delivery_address": "Test",
        "confirmed": False,
    }
    added = client.post(
        "/agent/turn",
        headers=auth_headers(token_a),
        json=request,
    )
    assert added.status_code == 200
    assert added.json()["action"] == "answer"

    legacy_cart = client.get("/cart/shared-agent-session")
    assert legacy_cart.status_code == 200
    assert legacy_cart.json()["items"] == []

    cart_b = client.get("/api/cart", headers=auth_headers(token_b))
    assert cart_b.status_code == 200
    assert cart_b.json()["items"] == []


def test_authenticated_agent_uses_server_profile_not_client_claims(
    client: TestClient,
) -> None:
    token = eval_token(client)
    response = client.post(
        "/agent/turn",
        headers=auth_headers(token),
        json={
            "session_id": "profile-override",
            "message": "show restaurants",
            "profile": {
                "diet": "nonveg",
                "allergens": [],
                "city": "Pune",
            },
            "user_lat": 12.9716,
            "user_lng": 77.5946,
            "delivery_address": "Client address",
            "confirmed": False,
        },
    )
    assert response.status_code == 200
    cards = response.json()["restaurant_cards"]
    assert cards
    assert all(card["city"] == "Bengaluru" for card in cards)
    assert all(
        dish["veg_type"] == "veg"
        for card in cards
        for dish in card["dishes"]
    )


def test_password_reset_one_time_and_session_invalidation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PASSWORD_RESET_DEV_MODE", "true")
    email = f"reset-{uuid4().hex}@example.com"
    registered = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "old-password",
            "name": "Reset Test",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert registered.status_code == 200
    old_token = registered.json()["token"]

    unrelated_email = f"unrelated-{uuid4().hex}@example.com"
    unrelated = client.post(
        "/api/auth/register",
        json={
            "email": unrelated_email,
            "password": "unrelated-password",
            "name": "Unrelated",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert unrelated.status_code == 200

    forgot = client.post(
        "/api/auth/forgot-password",
        json={"email": email},
    )
    assert forgot.status_code == 200
    raw_reset = forgot.json()["dev_reset_token"]

    reset = client.post(
        "/api/auth/reset-password",
        json={"token": raw_reset, "password": "new-password"},
    )
    assert reset.status_code == 200

    old_login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "old-password"},
    )
    assert old_login.status_code == 401
    new_login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "new-password"},
    )
    assert new_login.status_code == 200

    old_session = client.get(
        "/api/auth/me",
        headers=auth_headers(old_token),
    )
    assert old_session.status_code == 401

    reused = client.post(
        "/api/auth/reset-password",
        json={"token": raw_reset, "password": "another-password"},
    )
    assert reused.status_code == 400

    unrelated_login = client.post(
        "/api/auth/login",
        json={
            "email": unrelated_email,
            "password": "unrelated-password",
        },
    )
    assert unrelated_login.status_code == 200


def test_password_reset_expired_token_is_rejected(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PASSWORD_RESET_DEV_MODE", "true")
    email = f"expired-reset-{uuid4().hex}@example.com"
    client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "old-password",
            "name": "Expired Reset",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    forgot = client.post(
        "/api/auth/forgot-password",
        json={"email": email},
    )
    raw_reset = forgot.json()["dev_reset_token"]
    with SessionLocal() as db:
        reset_row = db.get(
            PasswordResetToken,
            hashlib.sha256(raw_reset.encode("utf-8")).hexdigest(),
        )
        assert reset_row is not None
        reset_row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()

    response = client.post(
        "/api/auth/reset-password",
        json={"token": raw_reset, "password": "new-password"},
    )
    assert response.status_code == 400


def test_forgot_password_does_not_enumerate_accounts(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PASSWORD_RESET_DEV_MODE", "true")
    response = client.post(
        "/api/auth/forgot-password",
        json={"email": "unknown-user@example.invalid"},
    )
    assert response.status_code == 200
    assert "dev_reset_token" not in response.json()
    assert "If an account exists" in response.json()["message"]


def test_auth_endpoints_reject_invalid_email(
    client: TestClient,
) -> None:
    register = client.post(
        "/api/auth/register",
        json={
            "email": "not-an-email",
            "password": "password123",
            "name": "Invalid Email",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    login = client.post(
        "/api/auth/login",
        json={"email": "not-an-email", "password": "password123"},
    )
    forgot = client.post(
        "/api/auth/forgot-password",
        json={"email": "not-an-email"},
    )
    assert register.status_code == 422
    assert login.status_code == 422
    assert forgot.status_code == 422


def test_password_reset_dev_token_is_hidden_in_production(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PASSWORD_RESET_DEV_MODE", "true")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.setattr(
        main_module,
        "_check_password_reset_rate_limit",
        lambda key: False,
    )
    email = f"prod-reset-{uuid4().hex}@example.com"
    client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "password123",
            "name": "Production Reset",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    response = client.post(
        "/api/auth/forgot-password",
        json={"email": email},
    )
    assert response.status_code == 503
    assert "dev_reset_token" not in response.json()
    assert "not configured" in response.json()["detail"].lower()
    unknown = client.post(
        "/api/auth/forgot-password",
        json={"email": "unknown-production@example.invalid"},
    )
    assert unknown.status_code == 503
    assert unknown.json()["detail"] == response.json()["detail"]


def test_smtp_failure_invalidates_issued_reset_token(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    email = f"smtp-failure-{uuid4().hex}@example.com"
    registered = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "password123",
            "name": "SMTP Failure",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert registered.status_code == 200

    def fail_delivery(email_address: str, raw_token: str) -> None:
        raise smtplib.SMTPException("delivery failed")

    monkeypatch.setattr(
        main_module,
        "verify_password_reset_email_service",
        lambda: None,
    )
    monkeypatch.setattr(main_module, "send_password_reset_email", fail_delivery)
    response = client.post(
        "/api/auth/forgot-password",
        json={"email": email},
    )
    unknown = client.post(
        "/api/auth/forgot-password",
        json={"email": "unknown-smtp-failure@example.invalid"},
    )
    assert response.status_code == 503
    assert unknown.status_code == 200
    assert "service is unavailable" in response.json()["detail"].lower()

    with SessionLocal() as db:
        user = db.query(User).filter(User.email == email).one()
        token = (
            db.query(PasswordResetToken)
            .filter(PasswordResetToken.user_id == user.id)
            .one()
        )
        assert token.used_at is not None


def test_smtp_preflight_failure_does_not_enumerate_accounts(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setattr(
        main_module,
        "_check_password_reset_rate_limit",
        lambda key: True,
    )
    email = f"preflight-{uuid4().hex}@example.com"
    registered = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "password123",
            "name": "Preflight",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert registered.status_code == 200

    def fail_preflight() -> None:
        raise smtplib.SMTPException("connection failed")

    monkeypatch.setattr(
        main_module,
        "verify_password_reset_email_service",
        fail_preflight,
    )
    known = client.post(
        "/api/auth/forgot-password",
        json={"email": email},
    )
    unknown = client.post(
        "/api/auth/forgot-password",
        json={"email": "unknown@example.invalid"},
    )
    assert known.status_code == unknown.status_code == 503
    assert known.json() == unknown.json()


def test_password_reset_rate_limit_is_generic(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("PASSWORD_RESET_DEV_MODE", "true")
    email = f"limited-reset-{uuid4().hex}@example.com"
    responses = [
        client.post(
            "/api/auth/forgot-password",
            json={"email": email},
        )
        for _ in range(6)
    ]
    assert [response.status_code for response in responses] == [
        200, 200, 200, 200, 200, 429,
    ]
    assert "sent" not in responses[-1].json()["detail"].lower()


def test_authenticated_agent_stream_emits_real_audit_events(
    client: TestClient,
) -> None:
    token = eval_token(client)
    response = client.post(
        "/agent/turn/stream",
        headers=auth_headers(token),
        json={
            "session_id": "stream-session",
            "message": "show restaurants",
            "profile": {
                "diet": "veg",
                "allergens": [],
                "city": "Bengaluru",
            },
            "user_lat": 12.9716,
            "user_lng": 77.5946,
            "delivery_address": "Test",
            "confirmed": False,
        },
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert '"type": "status"' in response.text
    assert '"type": "tool"' in response.text
    assert '"type": "done"' in response.text


def test_customer_preview_requires_profile_or_request_address(
    client: TestClient,
) -> None:
    token = eval_token(client)
    headers = auth_headers(token)
    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert added.status_code == 200

    missing = client.post(
        "/api/orders/preview",
        headers=headers,
        json={
            "delivery_address": "",
            "user_lat": 12.9716,
            "user_lng": 77.5946,
        },
    )
    assert missing.status_code == 409

    updated = client.put(
        "/api/profile",
        headers=headers,
        json={"address": "123 Test Road, Bengaluru"},
    )
    assert updated.status_code == 200

    preview = client.post(
        "/api/orders/preview",
        headers=headers,
        json={
            "delivery_address": "",
            "user_lat": 12.9716,
            "user_lng": 77.5946,
        },
    )
    assert preview.status_code == 200
    assert preview.json()["confirmation_id"]
