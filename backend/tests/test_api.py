import asyncio
import json
from datetime import date, timedelta

import httpx
import pytest

from app.config import Settings
from app.main import create_app


@pytest.fixture
def app(tmp_path):
    return create_app(Settings(database_path=tmp_path / "trips.sqlite", checkpoint_path=tmp_path / "checkpoints.sqlite", mcp_config_path=tmp_path / "missing-mcp.json"))


def client(app, **kwargs):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver", **kwargs)


def trip_body(**updates):
    return {"destination": "Jaipur", "start_date": str(date.today() + timedelta(days=10)), "end_date": str(date.today() + timedelta(days=12)), **updates}


def events(response):
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


async def make_trip(http, **updates):
    trace = events(await http.post("/api/trips", json=trip_body(**updates)))
    assert trace[-1]["type"] == "plan", trace[-1]
    return trace[-1]["data"], trace


def test_sse_plan_is_persisted_with_planning_tools_recovery_and_cookie(app):
    async def scenario():
        async with client(app) as http:
            plan, trace = await make_trip(http, simulate_failure="maps_timeout")
            assert trace[0]["type"] == "planning"
            assert {event["type"] for event in trace} >= {"planning", "tool", "recovery", "validation", "plan"}
            assert len([event for event in trace if event["type"] == "recovery"]) == 1
            assert plan["mode"] == "demo"
            assert (await http.get(f"/api/trips/{plan['id']}")).json() == plan
            assert len(http.cookies["roam_session"]) == 64
            assert plan["hotels"] and plan["places"] and plan["days"]
    asyncio.run(scenario())


def test_owner_cookie_is_http_only_and_another_session_cannot_read_or_mutate(app):
    async def scenario():
        async with client(app) as owner, client(app) as stranger:
            health = await owner.get("/api/health")
            assert "HttpOnly" in health.headers["set-cookie"]
            assert "SameSite=lax" in health.headers["set-cookie"]
            plan, _ = await make_trip(owner)
            path = f"/api/trips/{plan['id']}"
            assert (await stranger.get(path)).status_code == 404
            assert (await stranger.post(path + "/revise", json={"message": "Change this trip"})).status_code == 404
            assert (await stranger.post(path + "/bookings/quote", json={"offer_id": plan["selected_hotel_id"]})).status_code == 404
            quote = (await owner.post(path + "/bookings/quote", json={"offer_id": plan["selected_hotel_id"]})).json()
            assert (await stranger.post(f"/api/bookings/{quote['id']}/decision", json={"decision": "approve"})).status_code == 404
    asyncio.run(scenario())


def test_revision_excludes_places_and_preserves_trip_id(app):
    async def scenario():
        async with client(app) as http:
            plan, _ = await make_trip(http)
            excluded = plan["days"][0]["activities"][0]["place_id"]
            trace = events(await http.post(f"/api/trips/{plan['id']}/revise", json={"excluded_place_ids": [excluded]}))
            revised = trace[-1]["data"]
            assert revised["id"] == plan["id"]
            assert all(activity["place_id"] != excluded for day in revised["days"] for activity in day["activities"])
            assert revised["selected_hotel_id"] == plan["selected_hotel_id"]
            assert (await http.post(f"/api/trips/{plan['id']}/revise", json={"hotel_offer_id": "invented"})).status_code == 422
            assert (await http.post(f"/api/trips/{plan['id']}/revise", json={"included_place_ids": ["invented"]})).status_code == 422
    asyncio.run(scenario())


def test_natural_language_cheaper_hotel_revision_is_not_pinned_to_old_offer(app):
    async def scenario():
        async with client(app) as http:
            plan, _ = await make_trip(http)
            cheapest = min(plan["hotels"], key=lambda hotel: hotel["total_price"])["id"]
            assert cheapest != plan["selected_hotel_id"]
            trace = events(await http.post(f"/api/trips/{plan['id']}/revise", json={"message": "Find a cheaper hotel"}))
            assert trace[-1]["type"] == "plan", trace[-1]
            assert trace[-1]["data"]["selected_hotel_id"] == cheapest
    asyncio.run(scenario())


def test_booking_requires_separate_approval_and_returns_simulation_only(app):
    async def scenario():
        async with client(app) as http:
            plan, _ = await make_trip(http)
            response = await http.post(f"/api/trips/{plan['id']}/bookings/quote", json={"offer_id": plan["selected_hotel_id"]})
            assert response.status_code == 200
            quote = response.json()
            assert quote["simulation"] is True and quote["status"] == "awaiting_approval"
            assert app.state.store.confirmation(quote["id"]) is None
            path = f"/api/bookings/{quote['id']}/decision"
            assert (await http.post(path, json={"decision": "invalid"})).status_code == 422
            confirmation = (await http.post(path, json={"decision": "approve"})).json()
            assert confirmation["simulation"] is True
            assert confirmation["reference"].startswith("SIM-")
            assert "No hotel was booked" in confirmation["message"]
            assert (await http.post(path, json={"decision": "approve"})).json() == confirmation
            assert (await http.post(path, json={"decision": "reject"})).status_code == 409
    asyncio.run(scenario())


def test_booking_provider_timeout_returns_actionable_error(app, monkeypatch):
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://testserver") as http:
            plan, _ = await make_trip(http)
            class SlowProvider:
                async def refresh_offer(self, offer):
                    await asyncio.sleep(0.05)
                    return offer
            monkeypatch.setattr("app.booking.create_provider", lambda *_: SlowProvider())
            app.state.settings.tool_timeout_seconds = 0.001
            response = await http.post(f"/api/trips/{plan['id']}/bookings/quote", json={"offer_id": plan["selected_hotel_id"]})
            assert response.status_code == 503
            assert "timed out" in response.json()["detail"].lower()
    asyncio.run(scenario())


def test_origin_size_and_internal_booking_api_boundaries(app):
    async def scenario():
        async with client(app) as http:
            assert (await http.post("/api/trips", json=trip_body(), headers={"Origin": "https://untrusted.example"})).status_code == 403
            assert (await http.post("/api/trips", json=trip_body(), headers={"Content-Length": "40000"})).status_code == 413
            assert (await http.post("/api/dummy-bookings/reservations", json={"owner": "guessed", "quote_id": "guessed", "approved": True})).status_code == 403
            allowed = await http.get("/api/config", headers={"Origin": "http://localhost:5173"})
            assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
            assert "model_api_key" not in allowed.json()
            trace = events(await http.post("/api/trips", json=trip_body(), headers={"Origin": "http://localhost:5173"}))
            assert trace[-1]["type"] == "plan"
    asyncio.run(scenario())


@pytest.mark.parametrize("configured,origin", [
    ("http://127.0.0.1:5174", "http://localhost:5174"),
    ("http://localhost:5174", "http://127.0.0.1:5174"),
])
def test_configured_loopback_origin_accepts_both_hostnames(tmp_path, configured, origin):
    app = create_app(Settings(database_path=tmp_path / "origins.sqlite", frontend_origin=configured))

    async def scenario():
        async with client(app) as http:
            response = await http.post("/api/trips", json=trip_body(), headers={"Origin": origin})
            assert events(response)[-1]["type"] == "plan"
            assert response.headers["access-control-allow-origin"] == origin
            preflight = await http.options("/api/trips", headers={
                "Origin": origin, "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            })
            assert preflight.status_code == 200
            assert preflight.headers["access-control-allow-origin"] == origin
    asyncio.run(scenario())


def test_proxy_preserved_host_accepts_frontend_port_and_rejects_unrelated_origin(app):
    async def scenario():
        async with client(app) as http:
            headers = {"Host": "127.0.0.1:5174", "Origin": "http://127.0.0.1:5174"}
            response = await http.post("/api/trips", json=trip_body(), headers=headers)
            assert events(response)[-1]["type"] == "plan"
            denied = await http.post("/api/trips", json=trip_body(), headers={
                **headers, "Origin": "https://untrusted.example",
            })
            assert denied.status_code == 403
    asyncio.run(scenario())


def test_live_configuration_error_never_returns_demo_inventory(app):
    async def scenario():
        async with client(app) as http:
            trace = events(await http.post("/api/trips", json=trip_body(mode="live")))
            assert trace[-1]["type"] == "error"
            assert all(event["type"] != "plan" for event in trace)
            assert "demo-haveli" not in json.dumps(trace)
    asyncio.run(scenario())


def test_one_active_plan_per_session_and_completed_run_releases_slot(app, monkeypatch):
    from app.agent import TravelPlanner
    original = TravelPlanner.plan
    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()
        async def delayed_plan(self, *args, **kwargs):
            started.set()
            await release.wait()
            return await original(self, *args, **kwargs)
        monkeypatch.setattr(TravelPlanner, "plan", delayed_plan)
        async with client(app) as http:
            await http.get("/api/health")
            pending = asyncio.create_task(http.post("/api/trips", json=trip_body()))
            await asyncio.wait_for(started.wait(), timeout=2)
            try:
                blocked = await http.post("/api/trips", json=trip_body())
                assert blocked.status_code == 409
            finally:
                release.set()
                first = await asyncio.wait_for(pending, timeout=5)
            assert events(first)[-1]["type"] == "plan"
            assert events(await http.post("/api/trips", json=trip_body()))[-1]["type"] == "plan"
    asyncio.run(scenario())


def test_disabled_demo_and_invalid_trip_fail_before_streaming(tmp_path):
    app = create_app(Settings(database_path=tmp_path / "trips.sqlite", demo_enabled=False))
    async def scenario():
        async with client(app) as http:
            assert (await http.post("/api/trips", json=trip_body())).status_code == 403
            assert (await http.post("/api/trips", json=trip_body(end_date=str(date.today())))).status_code == 422
    asyncio.run(scenario())
