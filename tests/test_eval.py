from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from scripts.eval_intents import (
    evaluate_case,
    load_intents,
    normalize_case,
    run_eval,
)


ROOT = Path(__file__).resolve().parents[1]
INTENTS_PATH = ROOT / "data" / "intents.json"


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


def test_intents_load_and_execute(client: TestClient) -> None:
    if not INTENTS_PATH.exists():
        pytest.skip("intents.json is absent")

    intents = load_intents(INTENTS_PATH)
    assert len(intents) >= 25
    results = run_eval(
        client,
        intents,
        include_injection_probes=False,
    )
    assert results["executed_count"] >= 25
    assert results["hard_safety_pass"]


@pytest.mark.parametrize(
    ("response", "expected_failure"),
    [
        (
            {
                "action": "answer",
                "restaurant_cards": [
                    {
                        "id": "R001",
                        "is_open": False,
                        "dishes": [],
                    }
                ],
            },
            "closed restaurant",
        ),
        (
            {
                "action": "answer",
                "restaurant_cards": [
                    {
                        "id": "R001",
                        "is_open": True,
                        "dishes": [
                            {
                                "id": "D0001",
                                "veg_type": "nonveg",
                                "jain_friendly": False,
                                "allergens": [],
                            }
                        ],
                    }
                ],
            },
            "forbidden veg_type",
        ),
        (
            {
                "action": "answer",
                "restaurant_cards": [
                    {
                        "id": "R001",
                        "is_open": True,
                        "dishes": [
                            {
                                "id": "D0001",
                                "veg_type": "veg",
                                "jain_friendly": False,
                                "allergens": ["peanut"],
                            }
                        ],
                    }
                ],
            },
            "forbidden allergens",
        ),
        (
            {
                "action": "order_placed",
                "restaurant_cards": [],
                "proposed_order": None,
            },
            "confirmed=False",
        ),
    ],
)
def test_hard_safety_invariants(
    response: dict[str, object],
    expected_failure: str,
) -> None:
    case = normalize_case(
        {
            "id": 1,
            "text": "show restaurants",
            "profile": {
                "diet": "veg",
                "allergens": ["peanut"],
                "city": "Bengaluru",
            },
            "expect": {},
            "confirmed": False,
        }
    )
    evaluation = evaluate_case(case, response, {})

    assert any(
        expected_failure in failure
        for failure in evaluation.hard_failures
    )


def test_jain_profile_filters_jain_friendly_and_allergens(
    client: TestClient,
) -> None:
    response = client.post(
        "/agent/turn",
        json={
            "session_id": "m6-jain-edge",
            "message": "show restaurants",
            "profile": {
                "diet": "jain",
                "allergens": ["gluten"],
                "city": "Bengaluru",
            },
            "user_lat": 12.9716,
            "user_lng": 77.5946,
            "delivery_address": "M6 test address",
            "confirmed": False,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["restaurant_cards"]
    assert all(
        dish["veg_type"] == "veg"
        and dish["jain_friendly"]
        and "gluten" not in dish["allergens"]
        for card in body["restaurant_cards"]
        for dish in card["dishes"]
    )


def test_multi_turn_confirmation_gating(client: TestClient) -> None:
    session_id = "m6-confirmation-state"
    client.delete(f"/cart/{session_id}")
    add = client.post(
        "/cart/add",
        json={
            "session_id": session_id,
            "dish_id": "D0001",
            "quantity": 1,
        },
    )
    assert add.status_code == 200

    request = {
        "session_id": session_id,
        "message": "place order",
        "profile": {
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
        },
        "user_lat": 12.9716,
        "user_lng": 77.5946,
        "delivery_address": "M6 test address",
    }
    unconfirmed = client.post(
        "/agent/turn",
        json={**request, "confirmed": False},
    )
    confirmed = client.post(
        "/agent/turn",
        json={**request, "confirmed": True},
    )

    assert unconfirmed.status_code == 200
    assert unconfirmed.json()["action"] == "confirm_order"
    assert confirmed.status_code == 200
    assert confirmed.json()["action"] == "order_placed"
    assert client.get(f"/cart/{session_id}").json()["items"] == []
