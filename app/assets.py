from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, TypeVar

ASSET_DIR = Path(__file__).resolve().parents[1] / "restaurant-assets"


RESTAURANT_IMAGES: dict[str, str] = {
    "R001": "Chaat Hub Indian Street-Food Restaurant.png",
    "R007": "dosa junction 7.webp",
    "R013": "spice junction.webp",
    "R019": "Royal co 19 Restuarant.webp",
    "R025": "dosa co 25.webp",
    "R031": "biryani express 31 Restuarant.webp",
    "R037": "urban co 37.webp",
    "R043": "grill co 43 Restuarant.webp",
    "R049": "chaat house 49 Restuaranat.webp",
    "R055": "desi cafe 55.webp",
    "R061": "royal darbar 61 Restuarant.webp",
    "R067": "dragon hub 67.webp",
    "R073": "tadka cafe 73.webp",
    "R079": "spice kitchen 79 Restuarant.webp",
    "R085": "sweet corner 85.webp",
    "R091": "sweet junction 91.webp",
    "R097": "dose junction 97.webp",
    "R103": "green cafe 103.webp",
    "R109": "urban junction 109.webp",
    "R115": "urban point 115.webp",
}


def _normalize_dish_name(name: str) -> str:
    normalized = re.sub(
        r"\s*\((regular|large|combo|special)\)\s*$",
        "",
        name.strip(),
        flags=re.IGNORECASE,
    )
    normalized = normalized.lower()
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized)
    return " ".join(normalized.split())


DISH_IMAGES: dict[str, str] = {
    _normalize_dish_name(name): filename
    for name, filename in (
        ("Aloo Paratha", "Aloo Paratha.webp"),
        ("Bhelpuri", "Bhelpuri.webp"),
        ("Butter Chicken", "Butter Chicken.webp"),
        ("Chettinad Chicken", "Chettinad Chicken.webp"),
        ("Chicken Kathi Roll", "Chicken Kathi Roll.webp"),
        ("Chilli Paneer", "Chilli Paneer.webp"),
        ("Chocolate Brownie", "Chocolate Brownie.webp"),
        ("Chole Bhature", "Chole Bhature.webp"),
        ("Dabeli", "Dabeli.webp"),
        ("Dal Makhni", "Dal Makhni.webp"),
        ("Dal Makhani", "Dal Makhni.webp"),
        ("Egg Fried Rice", "Egg Fried Rice (Large).webp"),
        ("Fruit Custard", "Fruit Custard.webp"),
        ("Idli Sambar", "Idli Sambar.webp"),
        ("Jeera Rice", "Jeera Rice.webp"),
        ("Kadai Paneer", "Kadai Paneer.webp"),
        ("Kung Pao Chicken", "Kung Pao Chicken.webp"),
        ("Lemon Rice", "Lemon Rice (Regular).webp"),
        ("Masala Dosa", "Masala Dosa(Regular).webp"),
        ("Medu Vada", "Medu Vada.webp"),
        ("Mysore Masala Dosa", "Mysore Masala Dosa.webp"),
        ("Paneer Butter Masala", "Paneer Butter Masala.webp"),
        ("Pani Puri", "Pani puri.webp"),
        ("Pav Bhaji", "Pav Bhaji.webp"),
        ("Peanut Chikki", "Peanut Chikki (Regular).webp"),
        ("Rasmalai", "Rasmalai.webp"),
        ("Rava Upma", "Rava Upma.webp"),
        ("Rogan Josh", "Rogan Josh (Combo).webp"),
        ("Schezwan Fried Rice", "Schezwan Fried Rice.webp"),
        ("Vada Pav", "Vada pav.webp"),
        ("Veg Hakka Noodles", "Veg Hakka Noodles.webp"),
        ("Veg Manchurian", "Veg Manchurian (Large).webp"),
    )
}


def restaurant_image_url(restaurant_id: str) -> str | None:
    filename = RESTAURANT_IMAGES.get(restaurant_id)
    if filename is None:
        return None
    path = ASSET_DIR / filename
    if not path.is_file():
        return None
    return f"/restaurant-assets/{filename}"


def dish_image_url(dish_name: str) -> str | None:
    normalized = _normalize_dish_name(dish_name)
    filename = DISH_IMAGES.get(normalized)
    if filename is None:
        return None
    path = ASSET_DIR / filename
    if not path.is_file():
        return None
    return f"/restaurant-assets/{filename}"


def dish_category(dish_name: str) -> str:
    normalized = _normalize_dish_name(dish_name)
    if "(combo)" in dish_name.lower():
        return "Combos"
    if any(word in normalized for word in (
        "biryani", "rice", "dal", "roti", "bread", "naan",
        "paneer", "chicken", "mutton", "fish", "prawn", "crab",
    )):
        if "biryani" in normalized or "rice" in normalized:
            return "Rice & Biryani"
        return "Main Course"
    if any(word in normalized for word in (
        "dosa", "idli", "vada", "upma", "sambar",
    )) or "medu" in normalized:
        return "South Indian"
    if any(word in normalized for word in (
        "noodles", "manchurian", "schezwan", "chilli", "kung pao",
    )) or "fried rice" in normalized:
        return "Chinese"
    if any(word in normalized for word in (
        "chaat", "pani puri", "bhelpuri", "dabeli", "vada pav",
        "pav bhaji", "chole bhature", "roll",
    )) or "puri" in normalized:
        return "Street Food & Chaat"
    if any(word in normalized for word in (
        "brownie", "custard", "rasmalai", "chikki", "dessert",
        "cake", "ice cream",
    )):
        return "Desserts"
    if any(word in normalized for word in ("juice", "coffee", "tea", "lassi")):
        return "Beverages"
    return "Starters"


T = TypeVar("T")


def deduplicate_exact_dishes(dishes: Iterable[T]) -> list[T]:
    unique: list[T] = []
    seen: set[tuple[object, ...]] = set()
    for dish in sorted(
        dishes,
        key=lambda item: str(getattr(item, "id", "")),
    ):
        key = (
            str(getattr(dish, "restaurant_id", "")),
            str(getattr(dish, "name", "")).strip().lower(),
            str(getattr(dish, "veg_type", "")),
            bool(getattr(dish, "jain_friendly", False)),
            int(getattr(dish, "spice_level", 0)),
            tuple(sorted(str(item).lower() for item in getattr(dish, "allergens", []))),
            float(getattr(dish, "price", 0)),
            int(getattr(dish, "prep_minutes", 0)),
            float(getattr(dish, "rating", 0)),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(dish)
    return unique
