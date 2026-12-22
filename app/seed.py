import json
from pathlib import Path

from sqlalchemy.orm import Session

from app.database import Base, SessionLocal, engine
from app.models import Dish, Restaurant


DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def seed_database(session: Session | None = None) -> tuple[int, int, int]:
    owns_session = session is None
    db = session or SessionLocal()

    try:
        restaurant_records = json.loads(
            (DATA_DIR / "restaurants.json").read_text(encoding="utf-8")
        )
        dish_records = json.loads(
            (DATA_DIR / "dishes.json").read_text(encoding="utf-8")
        )

        for record in restaurant_records:
            db.merge(Restaurant(**record))
        for record in dish_records:
            db.merge(Dish(**record))

        db.commit()
        closed_count = sum(not record["is_open"] for record in restaurant_records)
        return len(restaurant_records), len(dish_records), closed_count
    finally:
        if owns_session:
            db.close()


def main() -> None:
    Base.metadata.create_all(bind=engine)
    restaurant_count, dish_count, closed_count = seed_database()
    print(
        f"Seeded {restaurant_count} restaurants, "
        f"{dish_count} dishes, {closed_count} closed restaurants."
    )


if __name__ == "__main__":
    main()
