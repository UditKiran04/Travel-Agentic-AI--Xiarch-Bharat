import asyncio
import json
import math
import os
import re
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import httpx
from pydantic import Field, ValidationError, model_validator

from app.config import Settings
from app.models import HotelOffer, Location, Model, Place, RouteLeg, Source, TripRequest, utcnow


class ProviderError(Exception):
    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class MCPServer(Model):
    transport: Literal["stdio", "streamable_http"]
    url: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env_vars: list[str] = Field(default_factory=list)
    headers_env: dict[str, str] = Field(default_factory=dict)
    allowed_tools: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def valid_transport(self):
        if self.transport == "stdio" and not self.command:
            raise ValueError("stdio server requires a command")
        if self.transport == "streamable_http":
            parsed = urlparse(self.url or "")
            if parsed.scheme != "https" and not (
                parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            ):
                raise ValueError("Remote MCP servers require HTTPS; HTTP is only allowed on loopback.")
            if not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("MCP server URL must have a host and no embedded credentials.")
        return self


class MCPBinding(Model):
    server: str
    tool: str


class MCPConfig(Model):
    servers: dict[str, MCPServer]
    capabilities: dict[str, MCPBinding]

    @model_validator(mode="after")
    def valid_bindings(self):
        required = {"search_hotels", "search_attractions", "route", "refresh_offer"}
        if set(self.capabilities) != required:
            raise ValueError("Configure exactly the four normalized read capabilities.")
        for binding in self.capabilities.values():
            server = self.servers.get(binding.server)
            if server is None or binding.tool not in server.allowed_tools:
                raise ValueError("Every capability must reference an explicitly allowed tool.")
        return self


class MCPProvider:
    """Calls admin-configured MCP servers exposing the documented normalized contract."""

    def __init__(self, config_path: Path, timeout: float = 15):
        try:
            self.config = MCPConfig.model_validate_json(config_path.read_text())
        except (OSError, ValueError):
            raise ProviderError("Live MCP configuration is missing or invalid. See mcp.example.json.") from None
        self.timeout = timeout

    @asynccontextmanager
    async def _session(self, server: MCPServer):
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
            from mcp.client.streamable_http import streamablehttp_client
        except ImportError:
            raise ProviderError("MCP support is not installed. Install the project dependencies with uv sync.") from None

        names = [*server.env_vars, *server.headers_env.values()]
        if any(not os.environ.get(name) for name in names):
            raise ProviderError("A configured MCP credential environment variable is missing.")
        if server.transport == "stdio":
            connection = stdio_client(StdioServerParameters(
                command=server.command,
                args=server.args,
                env={"PYTHONPATH": str(Path(__file__).resolve().parents[1]),
                     **{name: os.environ[name] for name in server.env_vars}},
            ))
        else:
            connection = streamablehttp_client(
                server.url,
                headers={header: os.environ[name] for header, name in server.headers_env.items()},
                timeout=timedelta(seconds=self.timeout),
            )
        async with connection as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                yield session

    async def _once(self, capability: str, arguments: dict):
        binding = self.config.capabilities[capability]
        server = self.config.servers[binding.server]
        async with self._session(server) as session:
            available = await session.list_tools()
            if binding.tool not in {tool.name for tool in available.tools}:
                raise ProviderError("A required MCP tool is unavailable on its configured server.")
            result = await session.call_tool(binding.tool, arguments)
            if result.isError:
                raise ProviderError("The MCP tool could not complete the request.")
            payload = getattr(result, "structuredContent", None)
            if payload is None:
                chunks = [block.text for block in result.content if getattr(block, "type", "") == "text"]
                if sum(len(chunk) for chunk in chunks) > 1_000_000:
                    raise ProviderError("MCP response exceeds the allowed size.")
                try:
                    payload = json.loads("".join(chunks))
                except (ValueError, TypeError):
                    raise ProviderError("The MCP tool returned invalid JSON.") from None
            if len(json.dumps(payload)) > 1_000_000:
                raise ProviderError("MCP response exceeds the allowed size.")
            # FastMCP wraps list return values under result when structured output is enabled.
            if isinstance(payload, dict) and set(payload) == {"result"}:
                payload = payload["result"]
            if isinstance(payload, dict) and "error" in payload:
                error = payload["error"]
                code = error.get("code") if isinstance(error, dict) else None
                raise ProviderError(
                    "Travel provider is temporarily unavailable." if code == "TRANSIENT" else
                    "Travel provider rejected the request or lacks required credentials.",
                    retryable=code == "TRANSIENT",
                )
            return payload

    async def _call(self, capability: str, arguments: dict):
        try:
            return await asyncio.wait_for(self._once(capability, arguments), timeout=self.timeout)
        except ProviderError:
            raise
        except (TimeoutError, ConnectionError, OSError, httpx.TimeoutException, httpx.TransportError):
            raise ProviderError("MCP connection timed out or became unavailable.", retryable=True) from None
        except Exception:
            # Transport exception groups may contain credentials; do not forward their repr.
            raise ProviderError("MCP connection failed. Check server configuration and credentials.") from None

    async def search_hotels(self, request: TripRequest) -> list[HotelOffer]:
        payload = await self._call("search_hotels", {"request": request.model_dump(mode="json")})
        try:
            if not isinstance(payload, list) or len(payload) > 20:
                raise ValueError("Expected at most 20 hotel offers")
            offers = [HotelOffer.model_validate(item) for item in payload]
            if any(o.currency != request.currency or o.nights != request.nights for o in offers):
                raise ValueError("Offer currency or stay length mismatch")
            return offers
        except (TypeError, ValueError, ValidationError):
            raise ProviderError("Hotel MCP returned invalid offers or mismatched stay details.") from None

    async def search_attractions(self, request: TripRequest) -> list[Place]:
        payload = await self._call("search_attractions", {"request": request.model_dump(mode="json")})
        try:
            if not isinstance(payload, list) or len(payload) > 40:
                raise ValueError("Expected at most 40 attractions")
            places = [Place.model_validate(item) for item in payload]
            if any(p.currency != request.currency for p in places):
                raise ValueError("Place currency mismatch")
            return places
        except (TypeError, ValueError, ValidationError):
            raise ProviderError("Maps MCP returned invalid place data.") from None

    async def route(self, origin: Location, destination: Location, mode: str) -> RouteLeg:
        payload = await self._call("route", {
            "origin": origin.model_dump(), "destination": destination.model_dump(), "mode": mode,
        })
        try:
            leg = RouteLeg.model_validate(payload)
            if leg.mode != mode:
                raise ValueError("Route travel mode mismatch")
            return leg
        except (TypeError, ValueError, ValidationError):
            raise ProviderError("Maps MCP returned invalid routing data.") from None

    async def refresh_offer(self, offer: HotelOffer) -> HotelOffer:
        payload = await self._call("refresh_offer", {"offer": offer.model_dump(mode="json")})
        try:
            refreshed = HotelOffer.model_validate(payload)
            if (refreshed.id, refreshed.hotel_id, refreshed.currency, refreshed.nights) != (
                offer.id, offer.hotel_id, offer.currency, offer.nights,
            ):
                raise ValueError("Offer identity changed")
            return refreshed
        except (TypeError, ValueError, ValidationError):
            raise ProviderError("Hotel MCP returned invalid refreshed offer data.") from None

    async def health(self) -> dict:
        return {"mode": "live", "servers": list(self.config.servers), "configured": True}


_JAIPUR_PLACES = [
    ("amber-fort", "Amber Fort", 26.9855, 75.8513, "heritage", 150, 200, "08:00–17:30"),
    ("panna-meena", "Panna Meena ka Kund", 26.9962, 75.8510, "architecture", 45, 0, "08:00–18:00"),
    ("jal-mahal", "Jal Mahal waterfront", 26.9535, 75.8462, "scenic", 45, 0, "06:00–20:00"),
    ("city-palace", "City Palace", 26.9258, 75.8237, "culture", 120, 300, "09:30–17:00"),
    ("jantar-mantar", "Jantar Mantar", 26.9248, 75.8246, "history", 75, 100, "09:00–17:00"),
    ("hawa-mahal", "Hawa Mahal", 26.9239, 75.8267, "architecture", 60, 100, "09:00–17:00"),
    ("albert-hall", "Albert Hall Museum", 26.9117, 75.8195, "museum", 90, 150, "09:00–17:00"),
    ("bapu-bazaar", "Bapu Bazaar", 26.9154, 75.8218, "shopping", 90, 0, "11:00–20:00"),
    ("nahargarh", "Nahargarh Fort", 26.9373, 75.8155, "scenic", 120, 100, "10:00–17:30"),
    ("patrika-gate", "Patrika Gate", 26.8533, 75.8070, "architecture", 45, 0, "06:00–20:00"),
    ("birla-mandir", "Birla Mandir", 26.8940, 75.8137, "culture", 60, 0, "08:00–12:00; 16:00–20:00"),
    ("jawahar-circle", "Jawahar Circle", 26.8508, 75.8067, "nature", 60, 0, "06:00–20:00"),
]


class DemoProvider:
    def __init__(self, request: TripRequest):
        self.request = request
        self.failed = False

    def _validate(self, request: TripRequest):
        destination = " ".join(re.split(r"[\s,]+", request.destination.casefold().strip()))
        if destination not in {"jaipur", "jaipur india", "jaipur rajasthan", "jaipur rajasthan india"} or request.currency != "INR":
            raise ProviderError("Demo mode supports Jaipur in INR. Select live mode for other destinations.")

    def _failure(self, capability: str):
        if self.failed:
            return
        requested = self.request.simulate_failure
        if (requested == "hotel_timeout" and capability == "hotels") or (
            requested == "maps_timeout" and capability == "places"
        ):
            self.failed = True
            raise ProviderError("Simulated provider timeout; retry the read request.", retryable=True)
        if requested == "invalid_response" and capability == "places":
            self.failed = True
            raise ProviderError("Simulated malformed response was rejected by schema validation.", retryable=True)

    async def search_hotels(self, request: TripRequest) -> list[HotelOffer]:
        self._validate(request)
        self._failure("hotels")
        hotels = [
            ("haveli", "Pink City Haveli · demo", 26.9221, 75.8171, 2800, 4.5, ["Wi-Fi", "Breakfast", "Courtyard"]),
            ("garden", "Aravalli Garden Stay · demo", 26.9168, 75.7998, 4200, 4.7, ["Wi-Fi", "Pool", "Breakfast"]),
            ("studio", "Old City Studio · demo", 26.9199, 75.8227, 1800, 4.2, ["Wi-Fi", "Kitchenette"]),
        ]
        return [HotelOffer(
            id=f"demo-{key}-{request.start_date}-{request.end_date}-{request.adults}-{request.rooms}",
            hotel_id=f"demo-{key}", name=name, location=Location(lat=lat, lng=lng),
            nightly_price=price * request.rooms, total_price=price * request.rooms * request.nights,
            currency="INR", nights=request.nights, rating=rating, amenities=amenities,
            cancellation_policy="Demo policy: free cancellation until 24 hours before check-in.",
            room_name=f"{request.rooms} room(s), {request.adults} adult(s) · simulated occupancy",
            source=Source(label="Synthetic demo hotel inventory", url="https://example.com/demo-hotels"),
            expires_at=utcnow() + timedelta(minutes=15),
        ) for key, name, lat, lng, price, rating, amenities in hotels]

    async def search_attractions(self, request: TripRequest) -> list[Place]:
        self._validate(request)
        self._failure("places")
        return [Place(
            id=key, name=name, location=Location(lat=lat, lng=lng), category=category,
            visit_minutes=minutes, estimated_cost=cost, currency="INR",
            opening_hours=hours, rating=4.5,
            description="Demo attraction: visit duration, rating, admission price, and opening hours are illustrative.",
            source=Source(label="Jaipur demo fixture · illustrative details", url=f"https://www.google.com/maps/search/?api=1&query={lat},{lng}"),
        ) for key, name, lat, lng, category, minutes, cost, hours in _JAIPUR_PLACES]

    async def route(self, origin: Location, destination: Location, mode: str) -> RouteLeg:
        lat1, lat2 = math.radians(origin.lat), math.radians(destination.lat)
        dlat, dlng = lat2 - lat1, math.radians(destination.lng - origin.lng)
        a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
        distance = 6371 * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0, 1 - a))) * 1.25
        speed = {"walk": 4.5, "drive": 24, "transit": 16}.get(mode)
        if speed is None:
            raise ProviderError("Unsupported travel mode.")
        return RouteLeg(
            from_place_id="origin", to_place_id="destination", mode=mode,
            duration_minutes=max(1, math.ceil(distance / speed * 60)), distance_km=round(distance, 2),
            polyline=[origin, destination], estimated=True,
            source=Source(label="Demo straight-line estimate; not road directions", url="https://example.com/demo-routes"),
        )

    async def refresh_offer(self, offer: HotelOffer) -> HotelOffer:
        offers = await self.search_hotels(self.request)
        match = next((item for item in offers if item.id == offer.id), None)
        if match is None:
            raise ProviderError("This demo offer is no longer available for the requested stay.")
        return match

    async def health(self) -> dict:
        return {"mode": "demo", "configured": True, "destination": "Jaipur", "currency": "INR"}


def create_provider(request: TripRequest, settings: Settings) -> DemoProvider | MCPProvider:
    if request.mode == "demo":
        if not settings.demo_enabled:
            raise ProviderError("Demo mode is disabled.")
        return DemoProvider(request)
    return MCPProvider(settings.mcp_config_path, settings.tool_timeout_seconds)
