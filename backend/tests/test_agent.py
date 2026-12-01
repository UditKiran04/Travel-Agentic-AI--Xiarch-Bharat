import asyncio
import importlib.util
from datetime import date, timedelta

import pytest

from app.agent import PlanningError, TravelPlanner
from app.agent_support import PlanSelection, SelectedDay, opening_window
from app.config import Settings
from app.models import TripRequest
from app.providers import DemoProvider, ProviderError


def request(**updates):
    return TripRequest(destination="Jaipur", start_date=date.today() + timedelta(days=10),
        end_date=date.today() + timedelta(days=12), **updates)


def run_plan(trip, provider=None, previous=None, settings=None):
    events = []

    async def emit(event):
        events.append(event)

    planner = TravelPlanner(settings or Settings(), provider or DemoProvider(trip))
    return asyncio.run(planner.plan(trip, emit, previous)), events


def test_demo_plan_has_grounded_costs_routes_and_visible_first_plan():
    trip = request(adults=3, rooms=2)
    plan, events = run_plan(trip)
    places = {place.id: place for place in plan.places}
    assert events[0].type == "planning"
    assert len(plan.days) == trip.nights + 1
    assert len(plan.days[-1].activities) <= 1
    assert plan.mode == "demo"
    assert any("Simulated" in warning for warning in plan.warnings)
    assert plan.budget.hotel_total == next(h.total_price for h in plan.hotels if h.id == plan.selected_hotel_id)
    for day in plan.days:
        assert day.estimated_cost == sum(activity.cost for activity in day.activities)
        for activity in day.activities:
            assert activity.cost == places[activity.place_id].estimated_cost * trip.adults
        for route in day.routes:
            assert route.to_place_id in places
            assert route.estimated
    assert plan.budget.estimated_total == plan.budget.hotel_total + plan.budget.activities_total
    assert plan.budget.remaining == trip.budget_total - plan.budget.estimated_total


@pytest.mark.parametrize("failure", ["hotel_timeout", "maps_timeout", "invalid_response"])
def test_transient_read_failure_is_retried_and_visible(failure):
    plan, events = run_plan(request(simulate_failure=failure))
    recoveries = [event for event in events if event.type == "recovery"]
    assert len(recoveries) == 1
    assert plan.hotels and plan.places
    assert any(event.data.get("attempt") == 2 for event in events)


def test_persistent_failure_returns_partial_plan_after_two_attempts():
    class FailedHotels(DemoProvider):
        hotel_calls = 0

        async def search_hotels(self, trip):
            self.hotel_calls += 1
            raise ProviderError("Hotel service is unavailable.", retryable=True)

    trip = request()
    provider = FailedHotels(trip)
    plan, events = run_plan(trip, provider)
    assert provider.hotel_calls == 2
    assert plan.selected_hotel_id is None
    assert plan.places
    assert any("partial" in warning for warning in plan.warnings)
    assert len([event for event in events if event.type == "recovery"]) == 1


def test_tight_budget_does_not_silently_select_unaffordable_hotel():
    plan, _ = run_plan(request(budget_total=1))
    assert plan.selected_hotel_id is None
    assert plan.budget.estimated_total <= plan.request.budget_total
    assert any("Accommodation costs are incomplete" in warning for warning in plan.warnings)


def test_revision_keeps_plan_id_and_respects_pace_and_exclusions():
    original, _ = run_plan(request())
    revised_request = request(message="Make the trip less busy", excluded_place_ids=["amber-fort"], included_place_ids=["patrika-gate"])
    revised, _ = run_plan(revised_request, previous=original)
    scheduled = [activity.place_id for day in revised.days for activity in day.activities]
    assert revised.id == original.id
    assert revised.request.pace == "relaxed"
    assert all(len(day.activities) <= 2 for day in revised.days)
    assert "amber-fort" not in scheduled
    assert "patrika-gate" in scheduled


def test_cheaper_revision_selects_cheapest_available_offer():
    plan, _ = run_plan(request(message="Find a cheaper hotel"))
    assert plan.selected_hotel_id == min(plan.hotels, key=lambda hotel: hotel.total_price).id


def test_unsupported_demo_destination_fails_explicitly():
    trip = TripRequest(destination="Paris", start_date=date.today() + timedelta(days=10), end_date=date.today() + timedelta(days=12))
    with pytest.raises(ProviderError, match="Jaipur"):
        run_plan(trip)


def test_unverified_model_place_id_is_rejected():
    class InventedPlacePlanner(TravelPlanner):
        async def _demo_selection(self, trip):
            return PlanSelection(days=[SelectedDay(place_ids=["invented"]), SelectedDay(), SelectedDay()], summary="Invalid")

    async def emit(_):
        pass

    trip = request()
    with pytest.raises(PlanningError, match="not returned"):
        asyncio.run(InventedPlacePlanner(Settings(), DemoProvider(trip)).plan(trip, emit))


def test_unknown_selected_hotel_is_rejected():
    with pytest.raises(PlanningError, match="not returned"):
        run_plan(request(selected_hotel_id="invented"))


def test_multiperiod_and_weekly_hours_are_not_misread_as_daily_windows():
    assert opening_window("09:30–17:00") == (570, 1020)
    assert opening_window("08:00–12:00; 16:00–20:00") is None
    assert opening_window("Mon 09:00–17:00") is None


@pytest.mark.skipif(importlib.util.find_spec("deepagents") is None, reason="Deep Agents is not installed in this offline environment")
@pytest.mark.parametrize("strategy", ["specialists", "single"])
def test_real_deepagents_graph_researches_with_scripted_model(tmp_path, monkeypatch, strategy):
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from pydantic import Field

    class ToolModel(FakeMessagesListChatModel):
        tool_sets: list[set[str]] = Field(default_factory=list)

        def bind_tools(self, tools, **kwargs):
            self.tool_sets.append({item.name if hasattr(item, "name") else item.get("function", item)["name"] for item in tools})
            return self

    trip = request(mode="live")
    provider = DemoProvider(trip.model_copy(update={"mode": "demo"}))
    hotel = asyncio.run(provider.search_hotels(trip))[0]
    selection = PlanSelection(hotel_offer_id=hotel.id, days=[SelectedDay(place_ids=["amber-fort"]), SelectedDay(place_ids=["city-palace"]), SelectedDay()], summary="Scripted graph integration test")
    research_responses = [
        AIMessage(content="", tool_calls=[{"name": "task", "args": {"description": "Research hotels for the exact request.", "subagent_type": "hotel-researcher"}, "id": "hotel-task"}]),
        AIMessage(content="", tool_calls=[{"name": "search_hotels", "args": {}, "id": "hotel-search"}]),
        AIMessage(content="Hotel offers returned."),
        AIMessage(content="", tool_calls=[{"name": "task", "args": {"description": "Research attractions for the exact request.", "subagent_type": "attraction-researcher"}, "id": "place-task"}]),
        AIMessage(content="", tool_calls=[{"name": "search_attractions", "args": {}, "id": "place-search"}]),
        AIMessage(content="Attractions returned."),
    ]
    if strategy == "single":
        research_responses = [research_responses[1], research_responses[4]]
    responses = [
        AIMessage(content="", tool_calls=[{"name": "execute", "args": {"command": "echo unavailable"}, "id": "disallowed-tool"}]),
        *research_responses,
        AIMessage(content="", tool_calls=[{"name": "PlanSelection", "args": selection.model_dump(), "id": "selection"}]),
    ]
    model = ToolModel(responses=responses)
    monkeypatch.setattr("langchain.chat_models.init_chat_model", lambda *args, **kwargs: model)
    plan, events = run_plan(trip, provider, settings=Settings(checkpoint_path=tmp_path / "checkpoints.sqlite", agent_strategy=strategy))
    assert plan.mode == "live"
    assert plan.selected_hotel_id == hotel.id
    expected_agents = {"coordinator"} if strategy == "single" else {"hotel-researcher", "attraction-researcher"}
    assert {event.data.get("agent") for event in events if event.type == "tool"} >= expected_agents
    assert model.tool_sets
    assert any("PlanSelection" in names for names in model.tool_sets)
    assert all(names <= {"task", "write_todos", "search_hotels", "search_attractions", "PlanSelection"} for names in model.tool_sets)
    if strategy == "single":
        assert all("task" not in names for names in model.tool_sets)
    assert (tmp_path / "checkpoints.sqlite").exists()
