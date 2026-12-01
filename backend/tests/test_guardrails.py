import asyncio
from datetime import date, timedelta

import pytest

from app.agent import TravelPlanner
from app.config import Settings
from app.guardrails import PlanValidationError, validate_plan
from app.models import TripRequest
from app.providers import DemoProvider


@pytest.fixture
def plan():
    request = TripRequest(destination="Jaipur", start_date=date.today() + timedelta(days=30),
                          end_date=date.today() + timedelta(days=33))

    async def emit(event):
        pass

    return asyncio.run(TravelPlanner(Settings(), DemoProvider(request)).plan(request, emit))


def test_valid_compiled_plan_passes(plan):
    assert not validate_plan(plan)


def test_rejects_invented_attraction(plan):
    plan.days[0].activities[0].place_id = "model-invented-place"
    with pytest.raises(PlanValidationError, match="unverified"):
        validate_plan(plan)


def test_rejects_overlapping_visits(plan):
    plan.days[0].activities[1].start_time = plan.days[0].activities[0].start_time
    with pytest.raises(PlanValidationError, match="overlapping"):
        validate_plan(plan)


def test_rejects_changed_prices(plan):
    plan.days[0].activities[0].cost += 100
    with pytest.raises(PlanValidationError, match="price differs"):
        validate_plan(plan)


def test_rejects_budget_miscalculation(plan):
    plan.budget.remaining += 50
    with pytest.raises(PlanValidationError, match="budget"):
        validate_plan(plan)


def test_rejects_missing_day(plan):
    plan.days.pop()
    with pytest.raises(PlanValidationError, match="arrival through checkout"):
        validate_plan(plan)


def test_rejects_route_that_cannot_fit_between_visits(plan):
    plan.days[0].routes[1].duration_minutes = 600
    with pytest.raises(PlanValidationError, match="travel"):
        validate_plan(plan)
