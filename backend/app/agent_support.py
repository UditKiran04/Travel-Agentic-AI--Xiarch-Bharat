import re
from datetime import timedelta

from pydantic import BaseModel, Field

from app.models import TripRequest


class SelectedDay(BaseModel):
    place_ids: list[str] = Field(default_factory=list)


class PlanSelection(BaseModel):
    hotel_offer_id: str | None = None
    days: list[SelectedDay]
    summary: str
    assumptions: list[str] = Field(default_factory=list)


def apply_demo_revision(request: TripRequest) -> TripRequest:
    message = request.message.casefold()
    if any(word in message for word in ("relax", "less busy", "slower")):
        return request.model_copy(update={"pace": "relaxed"})
    if any(word in message for word in ("more activities", "packed", "busier")):
        return request.model_copy(update={"pace": "packed"})
    return request


def clock(minutes: int) -> str:
    return f"{minutes // 60:02}:{minutes % 60:02}"


def opening_window(hours: str | None) -> tuple[int, int] | None:
    if not hours:
        return None
    # Weekly or multi-period schedules require provider-specific parsing.
    matches = re.findall(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)", hours)
    if len(matches) != 2 or re.search(r"mon|tue|wed|thu|fri|sat|sun", hours, re.I):
        return None
    opened, closed = (int(hour) * 60 + int(minute) for hour, minute in matches)
    return (opened, closed) if 0 <= opened < closed < 1440 else None


def trip_dates(request: TripRequest):
    return [request.start_date + timedelta(days=i) for i in range(request.nights + 1)]
