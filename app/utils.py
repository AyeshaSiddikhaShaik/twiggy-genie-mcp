import math


EARTH_RADIUS_KM = 6371.0
AVERAGE_CITY_SPEED_KMH = 25.0
PICKUP_BUFFER_MINUTES = 5.0


def haversine_distance_km(
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
) -> float:
    lat_delta = math.radians(lat2 - lat1)
    lng_delta = math.radians(lng2 - lng1)
    lat1_radians = math.radians(lat1)
    lat2_radians = math.radians(lat2)

    haversine = (
        math.sin(lat_delta / 2) ** 2
        + math.cos(lat1_radians)
        * math.cos(lat2_radians)
        * math.sin(lng_delta / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(haversine))


def calculate_eta_minutes(
    max_prep_minutes: int,
    restaurant_lat: float,
    restaurant_lng: float,
    user_lat: float,
    user_lng: float,
) -> int:
    distance_km = haversine_distance_km(
        restaurant_lat,
        restaurant_lng,
        user_lat,
        user_lng,
    )
    travel_minutes = distance_km / AVERAGE_CITY_SPEED_KMH * 60
    return max_prep_minutes + math.ceil(travel_minutes + PICKUP_BUFFER_MINUTES)
