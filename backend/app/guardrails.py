import math

from app.models import TripPlan


class PlanValidationError(ValueError):
    pass


def validate_plan(plan: TripPlan) -> list[str]:
    """Reject inconsistent facts; return explicit warnings for incomplete provider data."""
    request = plan.request
    places = {place.id: place for place in plan.places}
    hotels = {offer.id: offer for offer in plan.hotels}
    if len(places) != len(plan.places) or len(hotels) != len(plan.hotels):
        raise PlanValidationError("Provider returned duplicate place or offer identifiers.")
    if plan.selected_hotel_id and plan.selected_hotel_id not in hotels:
        raise PlanValidationError("Selected hotel was not returned by the provider.")
    if plan.mode != request.mode or plan.budget.currency != request.currency:
        raise PlanValidationError("Trip mode or currency does not match the request.")
    if any(offer.currency != request.currency or offer.nights != request.nights for offer in plan.hotels):
        raise PlanValidationError("Hotel offers do not match the trip currency or stay length.")
    if len(plan.days) != request.nights + 1:
        raise PlanValidationError("Plan must cover arrival through checkout.")
    seen_places = set()
    activity_total = 0
    for index, day in enumerate(plan.days):
        if (day.date - request.start_date).days != index or day.day_number != index + 1:
            raise PlanValidationError("Itinerary dates are not consecutive.")
        end = "00:00"
        day_total = 0
        for activity in day.activities:
            if activity.place_id not in places or activity.place_id in request.excluded_place_ids:
                raise PlanValidationError("Itinerary contains an unverified or excluded attraction.")
            if activity.start_time < end or activity.end_time <= activity.start_time:
                raise PlanValidationError("Itinerary contains overlapping or invalid activities.")
            if activity.place_id in seen_places:
                raise PlanValidationError("Attraction was scheduled more than once.")
            expected_cost = places[activity.place_id].estimated_cost * request.adults
            if not math.isclose(activity.cost, expected_cost, abs_tol=0.02):
                raise PlanValidationError("Activity price differs from its provider result.")
            seen_places.add(activity.place_id)
            end = activity.end_time
            day_total += activity.cost
        if not math.isclose(day.estimated_cost, day_total, abs_tol=0.02):
            raise PlanValidationError("Daily costs do not match the scheduled activities.")
        activity_total += day_total
        for route in day.routes:
            known_ids = set(places) | set(hotels) | {hotel.hotel_id for hotel in plan.hotels}
            if route.from_place_id not in known_ids or route.to_place_id not in known_ids:
                raise PlanValidationError("Route refers to an unknown place.")
            destination = next((activity for activity in day.activities if activity.place_id == route.to_place_id), None)
            origin = next((activity for activity in day.activities if activity.place_id == route.from_place_id), None)
            if destination is None:
                raise PlanValidationError("Route destination is not scheduled on this day.")
            def minutes(value):
                hour, minute = value.split(":")
                return int(hour) * 60 + int(minute)
            departure = minutes(origin.end_time) if origin else 9 * 60
            if departure + route.duration_minutes > minutes(destination.start_time):
                raise PlanValidationError("The scheduled travel time does not fit between visits.")
    budget = plan.budget
    expected_hotel = hotels[plan.selected_hotel_id].total_price if plan.selected_hotel_id else 0
    for actual, expected in [(budget.hotel_total, expected_hotel), (budget.activities_total, activity_total),
                             (budget.total_limit, request.budget_total),
                             (budget.estimated_total, budget.hotel_total + budget.activities_total + budget.transport_total),
                             (budget.remaining, budget.total_limit - budget.estimated_total)]:
        if not math.isfinite(actual) or not math.isclose(actual, expected, abs_tol=0.02):
            raise PlanValidationError("Trip budget does not match the underlying costs.")
    warnings = []
    if budget.remaining < 0:
        warnings.append("Estimated costs exceed your budget. Change the plan before booking.")
    if not plan.selected_hotel_id:
        warnings.append("No matching hotel is selected; accommodation is excluded from the estimate.")
    if plan.mode == "live":
        warnings.append("Admission, meals, and transport prices may be unavailable. The budget is incomplete, not a guaranteed trip total.")
    return warnings
