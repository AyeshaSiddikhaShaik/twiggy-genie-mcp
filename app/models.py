from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    city: Mapped[str] = mapped_column(String, nullable=False)
    cuisine: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str] = mapped_column(String, nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    rating: Mapped[float] = mapped_column(Float, nullable=False)
    open_hours: Mapped[str] = mapped_column(String, nullable=False)
    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False)
    price_band: Mapped[int] = mapped_column(
        Integer,
        CheckConstraint("price_band >= 1 AND price_band <= 4"),
        nullable=False,
    )


class Dish(Base):
    __tablename__ = "dishes"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("restaurants.id"),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    veg_type: Mapped[str] = mapped_column(String, nullable=False)
    jain_friendly: Mapped[bool] = mapped_column(Boolean, nullable=False)
    spice_level: Mapped[int] = mapped_column(
        Integer,
        CheckConstraint("spice_level >= 0 AND spice_level <= 5"),
        nullable=False,
    )
    allergens: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    prep_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    rating: Mapped[float] = mapped_column(Float, nullable=False)


class CartItem(Base):
    __tablename__ = "cart_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String, index=True, nullable=False)
    user_id: Mapped[str | None] = mapped_column(
        String,
        ForeignKey("users.id"),
        index=True,
        nullable=True,
    )
    dish_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("dishes.id"),
        nullable=False,
    )
    restaurant_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("restaurants.id"),
        nullable=False,
    )
    quantity: Mapped[int] = mapped_column(
        Integer,
        CheckConstraint("quantity >= 1"),
        nullable=False,
    )


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str | None] = mapped_column(
        String,
        ForeignKey("users.id"),
        index=True,
        nullable=True,
    )
    restaurant_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("restaurants.id"),
        nullable=False,
    )
    items_json: Mapped[list[dict[str, object]]] = mapped_column(JSON, nullable=False)
    delivery_address: Mapped[str] = mapped_column(String, nullable=False)
    user_lat: Mapped[float] = mapped_column(Float, nullable=False)
    user_lng: Mapped[float] = mapped_column(Float, nullable=False)
    total_price: Mapped[float] = mapped_column(Float, nullable=False)
    eta_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="confirmed")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    email: Mapped[str] = mapped_column(String, unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class UserProfile(Base):
    __tablename__ = "user_profiles"

    user_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("users.id"),
        primary_key=True,
    )
    name: Mapped[str] = mapped_column(String, nullable=False, default="")
    diet: Mapped[str] = mapped_column(String, nullable=False, default="veg")
    allergens: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    city: Mapped[str] = mapped_column(String, nullable=False)
    default_budget: Mapped[float] = mapped_column(Float, nullable=False, default=500)
    address: Mapped[str] = mapped_column(String, nullable=False, default="")


class AuthToken(Base):
    __tablename__ = "auth_tokens"

    token_hash: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("users.id"),
        index=True,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class OrderPreview(Base):
    __tablename__ = "order_previews"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("users.id"),
        index=True,
        nullable=False,
    )
    cart_snapshot: Mapped[list[dict[str, object]]] = mapped_column(
        JSON,
        nullable=False,
    )
    total_price: Mapped[float] = mapped_column(Float, nullable=False)
    delivery_address: Mapped[str] = mapped_column(String, nullable=False)
    user_lat: Mapped[float] = mapped_column(Float, nullable=False)
    user_lng: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class AgentConversation(Base):
    __tablename__ = "agent_conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String, index=True, nullable=False)
    user_id: Mapped[str | None] = mapped_column(
        String,
        ForeignKey("users.id"),
        index=True,
        nullable=True,
    )
    last_dish_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    last_restaurant_ids: Mapped[list[str]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    last_cuisine: Mapped[str | None] = mapped_column(String, nullable=True)
    last_max_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_spicy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_mild: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_cart_dish_id: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"

    token_hash: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("users.id"),
        index=True,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
