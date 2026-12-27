from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_email(value: str) -> str:
    normalized = value.strip().lower()
    if EMAIL_PATTERN.fullmatch(normalized) is None:
        raise ValueError("Invalid email address")
    return normalized


class RestaurantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    image_url: str | None = None


class DishResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    restaurant_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[str]
    price: float
    prep_minutes: int
    rating: float
    image_url: str | None = None
    category: str | None = None


class MenuResponse(BaseModel):
    restaurant: RestaurantResponse
    dishes: list[DishResponse]


class CartAddRequest(BaseModel):
    session_id: str = Field(min_length=1)
    dish_id: str = Field(min_length=1)
    quantity: int = Field(default=1, ge=1)


class CartItemResponse(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: float
    line_total: float


class CartResponse(BaseModel):
    items: list[CartItemResponse]
    subtotal: float
    restaurant: RestaurantResponse | None


class OrderCreateRequest(BaseModel):
    session_id: str = Field(min_length=1)
    delivery_address: str = Field(min_length=1)
    user_lat: float = Field(ge=-90, le=90)
    user_lng: float = Field(ge=-180, le=180)
    confirmed: bool = False


class OrderItemResponse(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: float
    line_total: float


class OrderResponse(BaseModel):
    id: str
    session_id: str
    restaurant_id: str
    items: list[OrderItemResponse]
    delivery_address: str
    user_lat: float
    user_lng: float
    total_price: float
    eta_minutes: int
    status: str
    created_at: datetime


class HealthResponse(BaseModel):
    status: str
    restaurants: int
    dishes: int


class AgentProfile(BaseModel):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=1)
    default_budget: float = Field(default=500, ge=0)


class EvalTokenRequest(BaseModel):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=1)
    budget: float = Field(default=500, ge=0)


class TokenResponse(BaseModel):
    token: str


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3)
    password: str = Field(min_length=8)
    name: str = Field(default="", max_length=100)
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=1)
    budget: float = Field(default=500, ge=0)

    @field_validator("email")
    @classmethod
    def email_must_be_valid(cls, value: str) -> str:
        return validate_email(value)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3)
    password: str = Field(min_length=8)

    @field_validator("email")
    @classmethod
    def email_must_be_valid(cls, value: str) -> str:
        return validate_email(value)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(min_length=3)

    @field_validator("email")
    @classmethod
    def email_must_be_valid(cls, value: str) -> str:
        return validate_email(value)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=1)
    password: str = Field(min_length=8)


class ProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    address: str | None = None
    city: str | None = Field(default=None, min_length=1)
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] | None = None
    allergens: list[str] | None = None
    default_budget: float | None = Field(default=None, ge=0)
    budget: float | None = Field(default=None, ge=0)


class UserProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str]
    city: str
    default_budget: float
    address: str


class AuthMeResponse(BaseModel):
    id: str
    email: str
    profile: UserProfileResponse


class AgentTurnRequest(BaseModel):
    session_id: str = Field(min_length=1)
    message: str = Field(min_length=1)
    profile: AgentProfile
    user_lat: float = Field(ge=-90, le=90)
    user_lng: float = Field(ge=-180, le=180)
    delivery_address: str = Field(min_length=1)
    confirmed: bool = False


class SanitizedDishResponse(DishResponse):
    recommendation_explanation: list[str] = Field(default_factory=list)


class SanitizedRestaurantCard(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    sanitized_description: str
    injection_blocked: bool
    blocked_categories: list[str]
    blocked_texts: list[str]
    is_open: bool
    rating: float
    dishes: list[SanitizedDishResponse]
    image_url: str | None = None


class AuditLog(BaseModel):
    blocked_injections: list[dict[str, object]]
    policy_decisions: list[dict[str, object]]
    tool_calls: list[dict[str, object]]
    eta_breakdown: dict[str, object]


class AgentTurnResponse(BaseModel):
    assistant_message: str
    action: Literal[
        "answer",
        "clarify",
        "confirm_order",
        "order_placed",
        "refused",
    ]
    proposed_order: CartResponse | OrderResponse | None
    audit_log: AuditLog
    restaurant_cards: list[SanitizedRestaurantCard]


class UserCartAddRequest(BaseModel):
    dish_id: str = Field(min_length=1)
    quantity: int = Field(default=1, ge=1)


class UserCartUpdateRequest(BaseModel):
    quantity: int = Field(ge=1)


class OrderPreviewRequest(BaseModel):
    delivery_address: str = Field(default="", max_length=500)
    user_lat: float = Field(ge=-90, le=90)
    user_lng: float = Field(ge=-180, le=180)


class UserOrderPlaceRequest(BaseModel):
    confirmation_id: str = Field(min_length=1)
    confirmed: bool = False
