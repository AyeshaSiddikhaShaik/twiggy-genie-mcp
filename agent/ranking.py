from dataclasses import dataclass
from typing import Iterable, Protocol


class RankableDish(Protocol):
    id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: float
    rating: float


class RankableRestaurant(Protocol):
    id: str
    cuisine: str
    rating: float


@dataclass(frozen=True)
class RankedDish:
    dish: RankableDish
    score: float
    reasons: tuple[str, ...]


def rank_dishes(
    *,
    dishes: Iterable[RankableDish],
    restaurant: RankableRestaurant,
    diet: str,
    allergens: Iterable[str],
    max_price: float,
    query: str = "",
    cuisine: str | None = None,
    category: str | None = None,
    spicy: bool = False,
    mild: bool = False,
) -> list[RankedDish]:
    forbidden = {str(item).lower() for item in allergens}
    query_terms = {
        term
        for term in query.lower().replace("₹", " ").replace("/", " ").split()
        if len(term) >= 3
        and term not in {
            "find",
            "show",
            "recommend",
            "something",
            "vegetarian",
            "budget",
            "friendly",
            "under",
            "rupees",
            "without",
        }
    }
    ranked: list[RankedDish] = []

    for dish in dishes:
        diet_safe = (
            dish.veg_type == "veg" and dish.jain_friendly
            if diet == "jain"
            else dish.veg_type == "veg"
            if diet == "veg"
            else dish.veg_type in {"veg", "egg"}
            if diet == "eggetarian"
            else dish.veg_type == "nonveg"
        )
        allergen_safe = not forbidden.intersection(
            str(item).lower() for item in dish.allergens
        )
        if not diet_safe or not allergen_safe:
            continue

        score = 0.0
        reasons: list[str] = []
        name = dish.name.lower()

        if cuisine is not None and restaurant.cuisine.lower() == cuisine.lower():
            score += 2.0
            reasons.append(f"{restaurant.cuisine} cuisine matches")

        matched_terms = sorted(term for term in query_terms if term in name)
        if matched_terms:
            score += 2.5 * len(matched_terms)
            reasons.append(f"Name matches {' and '.join(matched_terms)}")

        if category is not None:
            from app.assets import dish_category

            if dish_category(dish.name).lower() == category.lower():
                score += 1.5
                reasons.append(f"Fits the {category} category")

        if float(dish.price) <= max_price:
            budget_fit = max(0.0, 1.0 - float(dish.price) / max(max_price, 1.0))
            score += budget_fit
            reasons.append(f"Within your ₹{max_price:g} budget")

        if spicy and dish.spice_level >= 4:
            score += 1.5
            reasons.append("Spice level is 4 or 5")
        if mild and dish.spice_level <= 2:
            score += 1.5
            reasons.append("Mild spice level")

        score += min(float(dish.rating) / 5.0, 1.0)
        reasons.append(f"Verified dish rating {dish.rating:g}/5")
        reasons.append(f"Menu price ₹{float(dish.price):g}")

        ranked.append(
            RankedDish(
                dish=dish,
                score=round(score, 4),
                reasons=tuple(reasons),
            )
        )

    return sorted(
        ranked,
        key=lambda item: (
            -item.score,
            float(item.dish.price),
            item.dish.id,
        ),
    )
