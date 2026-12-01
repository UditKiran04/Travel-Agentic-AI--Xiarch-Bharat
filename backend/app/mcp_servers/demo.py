"""Executable fixture server for MCP protocol checks, never a live-data fallback."""

from mcp.server.fastmcp import FastMCP

from app.models import HotelOffer, Location, TripRequest
from app.providers import DemoProvider

mcp = FastMCP("Roam demo travel tools")


@mcp.tool()
async def search_hotels(request: dict) -> list[dict]:
    trip = TripRequest.model_validate(request)
    return [offer.model_dump(mode="json") for offer in await DemoProvider(trip).search_hotels(trip)]


@mcp.tool()
async def search_attractions(request: dict) -> list[dict]:
    trip = TripRequest.model_validate(request)
    return [place.model_dump(mode="json") for place in await DemoProvider(trip).search_attractions(trip)]


@mcp.tool()
async def route(origin: dict, destination: dict, mode: str) -> dict:
    from datetime import date, timedelta

    trip = TripRequest(destination="Jaipur", start_date=date.today(), end_date=date.today() + timedelta(days=1))
    result = await DemoProvider(trip).route(Location.model_validate(origin), Location.model_validate(destination), mode)
    return result.model_dump(mode="json")


@mcp.tool()
async def refresh_offer(offer: dict) -> dict:
    parsed = HotelOffer.model_validate(offer)
    from app.models import utcnow
    from datetime import timedelta

    return parsed.model_copy(update={"expires_at": utcnow() + timedelta(minutes=15)}).model_dump(mode="json")


if __name__ == "__main__":
    mcp.run(transport="stdio")
