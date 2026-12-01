"""Read-only MCP bridge over Google Places/Routes and Booking.com Demand v3.3.

Requires an enabled Google Maps account and Booking.com Managed Affiliate access.
No reservation or payment endpoint is exposed.
"""

import hashlib
import json
import math
import os
from datetime import timedelta

import httpx

from app.models import HotelOffer, Location, Place, RouteLeg, Source, TripRequest, utcnow
from app.providers import ProviderError


async def _post(url: str, body: dict, headers: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
            response = await client.post(url, json=body, headers=headers)
        if response.status_code == 429 or response.status_code >= 500:
            raise ProviderError("Provider temporarily unavailable.", retryable=True)
        if not response.is_success:
            raise ProviderError("Provider rejected the request. Check credentials and account access.")
        return response.json()
    except (httpx.TimeoutException, httpx.TransportError):
        raise ProviderError("Provider request timed out.", retryable=True) from None
    except ValueError:
        raise ProviderError("Provider returned invalid JSON.") from None


def _key(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ProviderError(f"Missing required {name} environment variable.")
    return value


async def _google_places(query: str, limit: int = 10, details: bool = True) -> list[dict]:
    fields = "places.id,places.displayName,places.location,places.googleMapsUri,places.primaryType"
    if details:
        fields += ",places.rating,places.regularOpeningHours,places.businessStatus,places.attributions"
    data = await _post("https://places.googleapis.com/v1/places:searchText", {
        "textQuery": query, "pageSize": limit, "languageCode": "en",
    }, {"X-Goog-Api-Key": _key("GOOGLE_MAPS_API_KEY"), "X-Goog-FieldMask": fields})
    return data.get("places", [])


async def _search_attractions(request: TripRequest) -> list[dict]:
    interests = ", ".join(request.interests) or "culture and sightseeing"
    rows = await _google_places(f"{interests} attractions in {request.destination}")
    result = []
    for row in rows:
        if row.get("businessStatus") in {"CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"}:
            continue
        location = row["location"]
        hours = row.get("regularOpeningHours", {}).get("weekdayDescriptions", [])
        attributions = "; ".join(a.get("provider", "") for a in row.get("attributions", []))
        place = Place(
            id=row["id"], name=row["displayName"]["text"],
            location=Location(lat=location["latitude"], lng=location["longitude"]),
            category=row.get("primaryType", "attraction"), rating=row.get("rating"),
            description="Visit duration is estimated. Admission price unavailable; excluded from budget."
                + (f" Attribution: {attributions}" if attributions else ""),
            estimated_cost=0, currency=request.currency, opening_hours="; ".join(hours) or None,
            source=Source(label="Google Maps", url=row["googleMapsUri"]),
        )
        result.append(place.model_dump(mode="json"))
    return result


def _decode_polyline(encoded: str) -> list[Location]:
    index, lat, lng = 0, 0, 0
    points = []
    while index < len(encoded):
        deltas = []
        for _ in range(2):
            shift, value = 0, 0
            while True:
                if index >= len(encoded) or shift > 35:
                    raise ProviderError("Provider returned an invalid route polyline.")
                byte = ord(encoded[index]) - 63
                index += 1
                value |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            deltas.append(~(value >> 1) if value & 1 else value >> 1)
        lat += deltas[0]
        lng += deltas[1]
        points.append(Location(lat=lat / 1e5, lng=lng / 1e5))
    return points


async def _route(origin: Location, destination: Location, mode: str) -> dict:
    if mode not in {"walk", "drive", "transit"}:
        raise ProviderError("Unsupported travel mode.")
    waypoint = lambda p: {"location": {"latLng": {"latitude": p.lat, "longitude": p.lng}}}
    data = await _post("https://routes.googleapis.com/directions/v2:computeRoutes", {
        "origin": waypoint(origin), "destination": waypoint(destination),
        "travelMode": {"walk": "WALK", "drive": "DRIVE", "transit": "TRANSIT"}[mode],
        "computeAlternativeRoutes": False,
    }, {
        "X-Goog-Api-Key": _key("GOOGLE_MAPS_API_KEY"),
        "X-Goog-FieldMask": "routes.duration,routes.distanceMeters,routes.polyline.encodedPolyline",
    })
    if not data.get("routes"):
        raise ProviderError("No route was available for the selected travel mode.")
    row = data["routes"][0]
    return RouteLeg(
        from_place_id="origin", to_place_id="destination", mode=mode,
        duration_minutes=math.ceil(float(row["duration"].removesuffix("s")) / 60),
        distance_km=row["distanceMeters"] / 1000,
        polyline=_decode_polyline(row.get("polyline", {}).get("encodedPolyline", "")),
        source=Source(label="Google Maps Routes", url="https://maps.google.com"),
    ).model_dump(mode="json")


async def _booking(endpoint: str, body: dict) -> dict:
    base = os.environ.get("BOOKING_BASE_URL", "https://demandapi.booking.com/3.3")
    if base not in {"https://demandapi.booking.com/3.3", "https://demandapi-sandbox.booking.com/3.3"}:
        raise ProviderError("BOOKING_BASE_URL must be an official Demand API v3.3 endpoint.")
    return await _post(f"{base}/{endpoint}", body, {
        "Authorization": f"Bearer {_key('BOOKING_API_TOKEN')}",
        "X-Affiliate-Id": _key("BOOKING_AFFILIATE_ID"),
    })


def _translated(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get("en-gb") or value.get("en-us") or value.get("fallback") or next(
            (text for text in value.values() if isinstance(text, str) and text), ""
        )
    return ""


def _normalize_hotels(rows: list[dict], details: list[dict], request: TripRequest) -> list[dict]:
    properties = {item["id"]: item for item in details}
    offers = []
    for row in rows:
        detail = properties.get(row["id"])
        if detail is None:
            continue
        products = row.get("products", [])
        if not products:
            continue
        product_ids = sorted(str(p["id"]) for p in products)
        digest = hashlib.sha256(json.dumps(product_ids).encode()).hexdigest()[:16]
        total = row["price"]["total"]["booker_currency"]
        currency = row["currency"]["booker"]
        if currency != request.currency:
            raise ProviderError("Hotel provider returned a different currency; no conversion was assumed.")
        coords = detail["location"]["coordinates"]
        policy = products[0].get("policies", {}).get("cancellation", {})
        cancellation = "Provider cancellation terms: " + json.dumps(policy) if policy else "Review cancellation terms on the provider page."
        room_id = str(products[0].get("room", ""))
        room = next((r for r in detail.get("rooms", []) if str(r["id"]) == room_id), {})
        url_data = row.get("url") or detail.get("url")
        booking_url = url_data.get("web") if isinstance(url_data, dict) else url_data
        if not booking_url:
            raise ProviderError("Hotel provider did not return a source URL.")
        score = detail.get("rating", {}).get("review_score")
        country = getattr(request, "booker_country", "IN")
        offer_id = f"booking:{row['id']}:{request.start_date}:{request.end_date}:{request.adults}:{request.rooms}:{country}:{digest}"
        offers.append(HotelOffer(
            id=offer_id, hotel_id=str(row["id"]), name=_translated(detail["name"]),
            location=Location(lat=coords["latitude"], lng=coords["longitude"]),
            nightly_price=round(total / request.nights, 2), total_price=total,
            currency=currency, nights=request.nights, rating=score / 2 if score is not None else None,
            cancellation_policy=cancellation, room_name=_translated(room.get("name")) or "Provider room selection",
            booking_url=booking_url, source=Source(label="Booking.com Demand API", url=booking_url),
            expires_at=utcnow() + timedelta(minutes=15),
        ).model_dump(mode="json"))
    return offers


async def _search_hotels(request: TripRequest, accommodation_ids: list[int] | None = None) -> list[dict]:
    body = {
        "booker": {"country": getattr(request, "booker_country", "IN").lower(), "platform": "desktop"},
        "checkin": request.start_date.isoformat(), "checkout": request.end_date.isoformat(),
        "currency": request.currency,
        "guests": {"number_of_adults": request.adults, "number_of_rooms": request.rooms},
        "extras": ["products", "extra_charges"], "rows": 10,
    }
    if accommodation_ids:
        body["accommodations"] = accommodation_ids
    else:
        places = await _google_places(request.destination, limit=1, details=False)
        if not places:
            raise ProviderError("Destination could not be located.")
        body["coordinates"] = {**places[0]["location"], "radius": 10}
    result = await _booking("accommodations/search", body)
    rows = result.get("data", [])[:5]
    if not rows:
        return []
    details = await _booking("accommodations/details", {
        "accommodations": [row["id"] for row in rows], "languages": ["en-gb"], "extras": ["rooms"],
    })
    return _normalize_hotels(rows, details.get("data", []), request)


async def _refresh_offer(offer: HotelOffer) -> dict:
    try:
        prefix, hotel_id, start, end, adults, rooms, country, _ = offer.id.split(":")
        if prefix != "booking" or hotel_id != offer.hotel_id:
            raise ValueError("Invalid offer identity")
        request = TripRequest(
            destination=offer.name, start_date=start, end_date=end, adults=adults, rooms=rooms,
            currency=offer.currency, mode="live", booker_country=country,
        )
    except ValueError:
        raise ProviderError("The hotel offer identifier is invalid or has expired.") from None
    refreshed = await _search_hotels(request, accommodation_ids=[int(hotel_id)])
    match = next((row for row in refreshed if row["id"] == offer.id), None)
    if match is None:
        return offer.model_copy(update={"available": False, "expires_at": utcnow()}).model_dump(mode="json")
    return match


async def _safe(operation) -> dict:
    try:
        return {"result": await operation}
    except ProviderError as exc:
        return {"error": {"code": "TRANSIENT" if exc.retryable else "PROVIDER_ERROR", "message": str(exc)}}
    except (KeyError, ValueError, TypeError):
        return {"error": {"code": "INVALID_RESPONSE", "message": "Provider response did not match the expected schema."}}


def create_server():
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("Roam read-only travel bridge")

    @server.tool()
    async def search_hotels(request: dict) -> dict:
        """Search date-specific Booking.com offers; returns normalized HotelOffer objects."""
        return await _safe(_search_hotels(TripRequest.model_validate(request)))

    @server.tool()
    async def search_attractions(request: dict) -> dict:
        """Find attractions with Google Places; admission prices are unknown, not free."""
        return await _safe(_search_attractions(TripRequest.model_validate(request)))

    @server.tool()
    async def route(origin: dict, destination: dict, mode: str) -> dict:
        """Get a Google Maps route, duration, distance, and decoded road geometry."""
        return await _safe(_route(Location.model_validate(origin), Location.model_validate(destination), mode))

    @server.tool()
    async def refresh_offer(offer: dict) -> dict:
        """Recheck the same hotel's current offer and price without creating any reservation."""
        return await _safe(_refresh_offer(HotelOffer.model_validate(offer)))

    return server


if __name__ == "__main__":
    create_server().run(transport="stdio")
