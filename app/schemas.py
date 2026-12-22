from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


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
