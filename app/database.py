import os
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./twiggy.db")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_schema() -> None:
    """Add ownership columns for databases created by earlier phases."""
    if not DATABASE_URL.startswith("sqlite"):
        return

    with engine.begin() as connection:
        profile_columns = {
            str(row[1])
            for row in connection.exec_driver_sql(
                "PRAGMA table_info(user_profiles)"
            )
        }
        if "name" not in profile_columns:
            connection.exec_driver_sql(
                "ALTER TABLE user_profiles ADD COLUMN name VARCHAR NOT NULL DEFAULT ''"
            )

        for table in ("cart_items", "orders"):
            columns = {
                str(row[1])
                for row in connection.exec_driver_sql(
                    f"PRAGMA table_info({table})"
                )
            }
            if "user_id" not in columns:
                connection.exec_driver_sql(
                    f"ALTER TABLE {table} ADD COLUMN user_id VARCHAR"
                )
            connection.exec_driver_sql(
                f"CREATE INDEX IF NOT EXISTS idx_{table}_user_id "
                f"ON {table}(user_id)"
            )
