from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from app.models import Location, TripRequest


def request_data(**updates):
    start = date.today() + timedelta(days=30)
    return {"destination": "Jaipur", "start_date": start, "end_date": start + timedelta(days=3), **updates}


@pytest.mark.parametrize("changes", [
    {"start_date": date.today() - timedelta(days=1)},
    {"end_date": date.today() + timedelta(days=30)},
    {"adults": 0},
    {"adults": 1, "rooms": 2},
    {"budget_total": -1},
    {"currency": "inr"},
    {"mode": "live", "simulate_failure": "hotel_timeout"},
])
def test_rejects_invalid_trip(changes):
    with pytest.raises(ValidationError):
        TripRequest(**request_data(**changes))


def test_checkout_date_determines_nights():
    assert TripRequest(**request_data()).nights == 3


def test_invalid_map_coordinates_rejected():
    with pytest.raises(ValidationError):
        Location(lat=91, lng=0)
