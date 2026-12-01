import asyncio
import importlib.util
import json
import sys
from contextlib import asynccontextmanager
from datetime import date, timedelta
from types import SimpleNamespace

import httpx
import pytest

from app.config import Settings
from app.models import HotelOffer, Location, TripRequest
from app.providers import DemoProvider, MCPProvider, ProviderError, create_provider

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def trip(**changes):
    values = dict(destination="Jaipur", start_date=date.today() + timedelta(days=30),
                  end_date=date.today() + timedelta(days=33))
    return TripRequest(**(values | changes))


def config_file(tmp_path, **changes):
    server = dict(transport="stdio", command=sys.executable,
                  args=["-m", "app.mcp_servers.demo"],
                  allowed_tools=["search_hotels", "search_attractions", "route", "refresh_offer"])
    config = {
        "servers": {"travel": server},
        "capabilities": {name: {"server": "travel", "tool": name} for name in server["allowed_tools"]},
    }
    config.update(changes)
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps(config))
    return path


async def test_demo_hotels_price_full_stay_and_rooms():
    request = trip(rooms=2, adults=4)
    offers = await DemoProvider(request).search_hotels(request)
    assert len(offers) == 3
    assert all(o.total_price == o.nightly_price * request.nights for o in offers)
    assert offers[0].nightly_price == 5600
    assert all("demo" in o.name and o.booking_url is None for o in offers)
    assert all(o.expires_at > o.source.retrieved_at for o in offers)


@pytest.mark.parametrize("destination,currency", [("Paris", "INR"), ("Jaipur", "USD"), ("Paris, not Jaipur", "INR")])
async def test_demo_rejects_unsupported_destination_or_currency(destination, currency):
    request = trip(destination=destination, currency=currency)
    with pytest.raises(ProviderError, match="supports Jaipur"):
        await DemoProvider(request).search_attractions(request)


@pytest.mark.parametrize("failure,method", [
    ("hotel_timeout", "search_hotels"), ("maps_timeout", "search_attractions"),
    ("invalid_response", "search_attractions"),
])
async def test_demo_failure_injected_once_then_recovers(failure, method):
    request = trip(simulate_failure=failure)
    provider = DemoProvider(request)
    with pytest.raises(ProviderError) as caught:
        await getattr(provider, method)(request)
    assert caught.value.retryable
    assert await getattr(provider, method)(request)


async def test_demo_places_cost_is_per_adult_and_locations_are_valid():
    request = trip(adults=4)
    places = await DemoProvider(request).search_attractions(request)
    assert len({p.id for p in places}) == len(places) == 12
    assert places[0].estimated_cost == 200
    assert all(p.source.url and p.location.lat > 26 for p in places)


async def test_demo_route_is_explicitly_an_estimate():
    provider = DemoProvider(trip())
    a, b = Location(lat=26.92, lng=75.82), Location(lat=26.98, lng=75.85)
    walk = await provider.route(a, b, "walk")
    drive = await provider.route(a, b, "drive")
    assert walk.duration_minutes > drive.duration_minutes > 0
    assert drive.estimated and drive.polyline == [a, b]


def test_live_mode_never_falls_back_to_demo(tmp_path):
    with pytest.raises(ProviderError, match="configuration"):
        create_provider(trip(mode="live"), Settings(mcp_config_path=tmp_path / "missing.json"))


def test_demo_can_be_disabled():
    with pytest.raises(ProviderError, match="disabled"):
        create_provider(trip(), Settings(demo_enabled=False))


def test_mcp_config_rejects_unallowlisted_binding(tmp_path):
    path = config_file(tmp_path)
    config = json.loads(path.read_text())
    config["capabilities"]["route"]["tool"] = "book_hotel"
    path.write_text(json.dumps(config))
    with pytest.raises(ProviderError, match="configuration"):
        MCPProvider(path)


@pytest.mark.parametrize("url", ["http://untrusted.example/mcp", "https://secret:password@example.com/mcp", "file:///tmp/server.py"])
def test_remote_mcp_requires_secure_url(tmp_path, url):
    path = config_file(tmp_path)
    config = json.loads(path.read_text())
    config["servers"]["travel"].update(transport="streamable_http", url=url)
    path.write_text(json.dumps(config))
    with pytest.raises(ProviderError):
        MCPProvider(path)


async def test_mcp_rejects_malformed_or_mismatched_offers(tmp_path, monkeypatch):
    provider = MCPProvider(config_file(tmp_path))
    offers = await DemoProvider(trip()).search_hotels(trip())

    async def mismatch(*args):
        return [offers[0].model_dump(mode="json") | {"currency": "USD"}]

    monkeypatch.setattr(provider, "_once", mismatch)
    with pytest.raises(ProviderError, match="mismatched stay"):
        await provider.search_hotels(trip())


async def test_mcp_rejects_unbounded_search_results(tmp_path, monkeypatch):
    provider = MCPProvider(config_file(tmp_path))
    offers = await DemoProvider(trip()).search_hotels(trip())

    async def oversized(*args):
        return [offers[0].model_dump(mode="json")] * 21

    monkeypatch.setattr(provider, "_once", oversized)
    with pytest.raises(ProviderError, match="invalid offers"):
        await provider.search_hotels(trip())


async def test_mcp_timeout_is_retryable_but_never_retried_in_provider(tmp_path, monkeypatch):
    provider = MCPProvider(config_file(tmp_path), timeout=0.01)
    calls = 0

    async def slow(*args):
        nonlocal calls
        calls += 1
        await asyncio.sleep(1)

    monkeypatch.setattr(provider, "_once", slow)
    with pytest.raises(ProviderError) as caught:
        await provider.search_hotels(trip())
    assert caught.value.retryable and calls == 1


async def test_mcp_never_exposes_raw_transport_errors(tmp_path, monkeypatch):
    provider = MCPProvider(config_file(tmp_path))

    async def failure(*args):
        raise RuntimeError("Authorization: Bearer very-secret-token")

    monkeypatch.setattr(provider, "_once", failure)
    with pytest.raises(ProviderError) as caught:
        await provider.search_hotels(trip())
    assert "very-secret-token" not in str(caught.value)


async def test_discovered_tool_must_exist_before_call(tmp_path, monkeypatch):
    provider = MCPProvider(config_file(tmp_path))

    @asynccontextmanager
    async def session(server):
        class MissingTool:
            async def list_tools(self):
                return SimpleNamespace(tools=[SimpleNamespace(name="book_hotel")])

            async def call_tool(self, *args):
                pytest.fail("Unallowlisted tool was called")

        yield MissingTool()

    monkeypatch.setattr(provider, "_session", session)
    with pytest.raises(ProviderError, match="unavailable"):
        await provider.search_hotels(trip())


async def test_structured_tool_error_maps_to_retryable(tmp_path, monkeypatch):
    provider = MCPProvider(config_file(tmp_path))

    @asynccontextmanager
    async def session(server):
        class Tool:
            async def list_tools(self):
                return SimpleNamespace(tools=[SimpleNamespace(name="search_hotels")])

            async def call_tool(self, *args):
                return SimpleNamespace(isError=False, structuredContent={
                    "error": {"code": "TRANSIENT", "message": "internal secret"}
                })

        yield Tool()

    monkeypatch.setattr(provider, "_session", session)
    with pytest.raises(ProviderError) as caught:
        await provider.search_hotels(trip())
    assert caught.value.retryable
    assert "internal secret" not in str(caught.value)


@pytest.mark.skipif(importlib.util.find_spec("mcp") is None, reason="MCP SDK is not installed")
async def test_actual_stdio_mcp_roundtrip_without_credentials(tmp_path):
    provider = MCPProvider(config_file(tmp_path), timeout=20)
    offers = await provider.search_hotels(trip())
    places = await provider.search_attractions(trip())
    assert len(offers) == 3 and len(places) == 12
    leg = await provider.route(places[0].location, places[1].location, "drive")
    assert leg.estimated and leg.distance_km > 0
    refreshed = await provider.refresh_offer(offers[0])
    assert refreshed.id == offers[0].id


async def test_live_bridge_missing_credentials_fails_closed(monkeypatch):
    from app.mcp_servers.live import _search_hotels

    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="GOOGLE_MAPS_API_KEY"):
        await _search_hotels(trip(mode="live"))


@pytest.mark.parametrize("status,retryable", [(401, False), (429, True), (503, True)])
async def test_rest_bridge_classifies_errors(monkeypatch, status, retryable):
    from app.mcp_servers.live import _post

    original = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(status, json={"private": "secret"}))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=transport))
    with pytest.raises(ProviderError) as caught:
        await _post("https://example.com", {}, {})
    assert caught.value.retryable == retryable
    assert "secret" not in str(caught.value)


def test_google_route_geometry_decodes_known_polyline():
    from app.mcp_servers.live import _decode_polyline

    points = _decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@")
    assert points == [Location(lat=38.5, lng=-120.2), Location(lat=40.7, lng=-120.95), Location(lat=43.252, lng=-126.453)]


def test_booking_normalization_preserves_total_currency_and_source():
    from app.mcp_servers.live import _normalize_hotels

    rows = [{"id": 10004, "currency": {"booker": "INR"}, "price": {"total": {"booker_currency": 9000}},
             "products": [{"id": "p1", "room": "r1", "policies": {"cancellation": {"type": "free_cancellation"}}}],
             "url": {"web": "https://www.booking.com/hotel/in/example.html"}}]
    details = [{"id": 10004, "name": {"en-gb": "Example hotel"},
                "location": {"coordinates": {"latitude": 26.92, "longitude": 75.82}},
                "rating": {"review_score": 8.6}, "rooms": [{"id": "r1", "name": {"en-gb": "Double room"}}]}]
    offer = HotelOffer.model_validate(_normalize_hotels(rows, details, trip())[0])
    assert offer.total_price == 9000 and offer.nightly_price == 3000
    assert offer.rating == 4.3 and offer.currency == "INR"
    assert offer.room_name == "Double room" and str(offer.source.url).startswith("https://www.booking.com/")
