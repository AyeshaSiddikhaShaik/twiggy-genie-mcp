from app.assets import dish_category
from agent.ranking import rank_dishes


class Dish:
    def __init__(
        self,
        dish_id: str,
        name: str,
        veg_type: str,
        jain_friendly: bool,
        spice_level: int,
        allergens: list[str],
        price: float,
        rating: float,
    ) -> None:
        self.id = dish_id
        self.name = name
        self.veg_type = veg_type
        self.jain_friendly = jain_friendly
        self.spice_level = spice_level
        self.allergens = allergens
        self.price = price
        self.rating = rating


class Restaurant:
    id = "R001"
    cuisine = "South Indian"
    rating = 4.2


def test_ranking_hard_filters_allergens_and_diet() -> None:
    dishes = [
        Dish("D1", "Masala Dosa", "veg", True, 2, [], 180, 4.3),
        Dish("D2", "Peanut Dosa", "veg", True, 3, ["peanut"], 160, 4.9),
        Dish("D3", "Chicken Dosa", "nonveg", False, 4, [], 220, 4.8),
    ]
    ranked = rank_dishes(
        dishes=dishes,
        restaurant=Restaurant(),
        diet="veg",
        allergens=["peanut"],
        max_price=250,
        query="dosa",
        cuisine="South Indian",
        category=dish_category("Masala Dosa"),
        mild=True,
    )
    assert [item.dish.id for item in ranked] == ["D1"]
    assert any("Within your" in reason for reason in ranked[0].reasons)


def test_ranking_prefers_query_budget_and_spice_consistently() -> None:
    dishes = [
        Dish("D1", "Plain Dosa", "veg", True, 2, [], 200, 4.0),
        Dish("D2", "Masala Dosa", "veg", True, 5, [], 160, 4.2),
    ]
    ranked = rank_dishes(
        dishes=dishes,
        restaurant=Restaurant(),
        diet="veg",
        allergens=[],
        max_price=250,
        query="masala dosa",
        cuisine="South Indian",
        category="South Indian",
        spicy=True,
    )
    assert ranked[0].dish.id == "D2"
    assert any("Name matches" in reason for reason in ranked[0].reasons)
