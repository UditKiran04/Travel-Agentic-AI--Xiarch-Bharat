from datetime import date, datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, model_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid4())


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Location(Model):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class Source(Model):
    label: str
    url: HttpUrl
    retrieved_at: AwareDatetime = Field(default_factory=utcnow)


class TripRequest(Model):
    destination: str = Field(min_length=2, max_length=120)
    start_date: date
    end_date: date
    adults: int = Field(default=2, ge=1, le=8)
    rooms: int = Field(default=1, ge=1, le=4)
    budget_total: float = Field(default=30000, gt=0, le=10_000_000)
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    booker_country: str = Field(default="IN", pattern=r"^[A-Z]{2}$")
    interests: list[str] = Field(default_factory=lambda: ["culture", "food"], max_length=8)
    pace: Literal["relaxed", "balanced", "packed"] = "balanced"
    transport: Literal["walk", "drive", "transit"] = "drive"
    message: str = Field(default="", max_length=2000)
    mode: Literal["demo", "live"] = "demo"
    simulate_failure: Literal["hotel_timeout", "maps_timeout", "invalid_response"] | None = None
    selected_hotel_id: str | None = None
    excluded_place_ids: list[str] = Field(default_factory=list, max_length=30)
    included_place_ids: list[str] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def valid_trip(self):
        nights = (self.end_date - self.start_date).days
        if not 1 <= nights <= 14:
            raise ValueError("Choose a stay between 1 and 14 nights; end date is hotel checkout.")
        if self.start_date < date.today():
            raise ValueError("Trip start date cannot be in the past.")
        if self.rooms > self.adults:
            raise ValueError("Each room needs at least one adult.")
        if self.mode == "live" and self.simulate_failure:
            raise ValueError("Failure injection is available in demo mode only.")
        if any(not interest.strip() or len(interest) > 60 for interest in self.interests):
            raise ValueError("Interests must be nonempty and under 60 characters.")
        return self

    @property
    def nights(self) -> int:
        return (self.end_date - self.start_date).days


class Place(Model):
    id: str
    name: str
    location: Location
    category: str
    description: str = ""
    rating: float | None = Field(default=None, ge=0, le=5)
    visit_minutes: int = Field(default=90, ge=15, le=480)
    estimated_cost: float = Field(default=0, ge=0, description="Estimated admission or meal cost per adult; unknown live prices are explicitly excluded.")
    currency: str = "INR"
    opening_hours: str | None = None
    source: Source


class HotelOffer(Model):
    id: str
    hotel_id: str
    name: str
    location: Location
    nightly_price: float = Field(ge=0)
    total_price: float = Field(ge=0)
    currency: str
    nights: int = Field(ge=1)
    rating: float | None = Field(default=None, ge=0, le=5)
    amenities: list[str] = Field(default_factory=list)
    cancellation_policy: str = "Check with the provider."
    room_name: str = "Standard room"
    booking_url: HttpUrl | None = None
    source: Source
    available: bool = True
    expires_at: AwareDatetime


class RouteLeg(Model):
    from_place_id: str
    to_place_id: str
    mode: Literal["walk", "drive", "transit"]
    duration_minutes: int = Field(ge=0)
    distance_km: float = Field(ge=0)
    polyline: list[Location] = Field(default_factory=list)
    estimated: bool = False
    source: Source


class Activity(Model):
    id: str = Field(default_factory=new_id)
    place_id: str
    title: str
    start_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    description: str = ""
    cost: float = Field(default=0, ge=0)
    kind: Literal["visit", "meal", "free_time"] = "visit"


class DayPlan(Model):
    day_number: int = Field(ge=1)
    date: date
    activities: list[Activity]
    routes: list[RouteLeg] = Field(default_factory=list)
    estimated_cost: float = Field(default=0, ge=0)


class Budget(Model):
    total_limit: float = Field(gt=0)
    hotel_total: float = Field(ge=0)
    activities_total: float = Field(ge=0)
    transport_total: float = Field(ge=0)
    estimated_total: float = Field(ge=0)
    currency: str
    remaining: float


class TripPlan(Model):
    id: str = Field(default_factory=new_id)
    request: TripRequest
    destination: str
    summary: str
    days: list[DayPlan]
    places: list[Place]
    hotels: list[HotelOffer]
    selected_hotel_id: str | None = None
    budget: Budget
    warnings: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    mode: Literal["demo", "live"]
    created_at: datetime = Field(default_factory=utcnow)


class ProgressEvent(Model):
    type: Literal["planning", "tool", "recovery", "validation", "plan", "error"]
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
    at: datetime = Field(default_factory=utcnow)


class RevisionRequest(Model):
    message: str = Field(default="", max_length=2000)
    hotel_offer_id: str | None = None
    excluded_place_ids: list[str] = Field(default_factory=list, max_length=30)
    included_place_ids: list[str] = Field(default_factory=list, max_length=30)


class BookingRequest(Model):
    offer_id: str = Field(min_length=1, max_length=200)


class BookingQuote(Model):
    id: str = Field(default_factory=new_id)
    trip_id: str
    offer_id: str
    hotel_name: str
    room_name: str
    check_in: date
    check_out: date
    adults: int
    rooms: int
    total_price: float
    currency: str
    cancellation_policy: str
    expires_at: AwareDatetime
    simulation: Literal[True] = True
    status: Literal["awaiting_approval", "confirmed", "rejected", "expired"] = "awaiting_approval"


class BookingDecision(Model):
    decision: Literal["approve", "reject"]


class BookingConfirmation(Model):
    id: str
    quote_id: str
    reference: str
    status: Literal["confirmed"] = "confirmed"
    simulation: Literal[True] = True
    message: str = "Simulated reservation only. No hotel was booked and no payment was taken."
