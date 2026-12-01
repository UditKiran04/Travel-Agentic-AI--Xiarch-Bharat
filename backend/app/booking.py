import asyncio
import os
from datetime import timedelta
from typing import Any

import httpx

from app.config import Settings
from app.models import BookingQuote, HotelOffer, TripPlan, utcnow
from app.providers import create_provider
from app.storage import Store, digest


class BookingError(ValueError):
    pass


def snapshot(plan: TripPlan, offer: HotelOffer) -> dict:
    return {
        "trip_id": plan.id, "offer_id": offer.id, "hotel_id": offer.hotel_id,
        "hotel_name": offer.name, "room_name": offer.room_name,
        "check_in": str(plan.request.start_date), "check_out": str(plan.request.end_date),
        "adults": plan.request.adults, "rooms": plan.request.rooms,
        "total_price": offer.total_price, "currency": offer.currency,
        "cancellation_policy": offer.cancellation_policy,
    }


class BookingService:
    def __init__(self, settings: Settings, store: Store, dummy_api: Any, token: str):
        self.settings = settings
        self.store = store
        self.transport = httpx.ASGITransport(app=dummy_api)
        self.headers = {"X-Dummy-Token": token}

    async def _http(self, method: str, path: str, **kwargs):
        async with httpx.AsyncClient(transport=self.transport, base_url="http://dummy-booking.local",
                                   headers=self.headers, timeout=10) as client:
            response = await client.request(method, path, **kwargs)
        if response.status_code >= 400:
            raise BookingError(response.json().get("detail", "Simulated booking provider failed."))
        return response.json()

    async def prepare(self, owner: str, plan: TripPlan, offer_id: str) -> BookingQuote:
        offer = next((offer for offer in plan.hotels if offer.id == offer_id), None)
        if offer is None or not offer.available:
            raise BookingError("Choose an available hotel from this trip's shortlist.")
        provider = create_provider(plan.request, self.settings)
        async with asyncio.timeout(self.settings.tool_timeout_seconds):
            refreshed = await provider.refresh_offer(offer)
        if not refreshed.available or refreshed.expires_at <= utcnow():
            raise BookingError("This hotel offer is no longer available. Refresh the trip.")
        if digest(snapshot(plan, offer)) != digest(snapshot(plan, refreshed)):
            raise BookingError("This offer changed. Refresh the trip before approving a booking.")
        if refreshed.total_price > plan.request.budget_total:
            raise BookingError("This stay exceeds your trip budget. Revise the budget before booking.")
        values = snapshot(plan, refreshed)
        quote_fields = {key: value for key, value in values.items() if key != "hotel_id"}
        quote = BookingQuote(**quote_fields, expires_at=min(refreshed.expires_at, utcnow() + timedelta(minutes=10)))

        async def request_dummy_booking() -> dict:
            """Request a simulated hotel quote through the dummy API. This never reserves a real hotel."""
            return await self._http("POST", "/quotes", json={
                "owner": owner, "quote": quote.model_dump(mode="json"),
                "fingerprint": digest({"owner": owner, **values}),
                "trip_fingerprint": digest(plan.model_dump(mode="json")),
            })

        if plan.mode == "demo":
            return BookingQuote.model_validate(await request_dummy_booking())
        if not os.environ.get("OPENAI_API_KEY") and self.settings.model.startswith("openai:"):
            raise BookingError("A model API key is required for live agent booking.")
        # The model selects the tool; all monetary and guest fields are server-bound closures.
        from langchain.agents import create_agent
        from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware
        from langchain_core.tools import tool

        captured = []

        @tool
        async def prepare_simulated_booking() -> dict:
            """Call the dummy booking API to prepare the user's selected hotel for human review."""
            if captured:
                return captured[0]
            result = await request_dummy_booking()
            captured.append(result)
            return result

        agent = create_agent(
            model=self.settings.model, tools=[prepare_simulated_booking],
            system_prompt="Prepare the selected simulated hotel booking by calling prepare_simulated_booking exactly once. Human approval is a separate step. Never claim a real reservation or payment.",
            middleware=[ModelCallLimitMiddleware(run_limit=3), ToolCallLimitMiddleware(run_limit=1)],
        )
        async with asyncio.timeout(self.settings.max_run_seconds):
            await agent.ainvoke({"messages": [{"role": "user", "content": "Prepare my selected hotel for approval."}]},
                                config={"recursion_limit": 8})
        if not captured:
            raise BookingError("The agent did not prepare a quote. Please try again.")
        return BookingQuote.model_validate(captured[0])

    async def decide(self, owner: str, quote_id: str, decision: str):
        quote, fingerprint, trip_fingerprint = self.store.get_quote(owner, quote_id)
        if decision == "reject":
            return self.store.reject(owner, quote_id)
        if quote.status == "rejected":
            raise BookingError("This quote was rejected. Request a new quote.")
        existing = self.store.confirmation(quote_id)
        if existing:
            return existing
        if quote.expires_at <= utcnow():
            raise BookingError("This quote expired. Request a new quote.")
        plan = self.store.get_trip(owner, quote.trip_id)
        if digest(plan.model_dump(mode="json")) != trip_fingerprint:
            raise BookingError("The trip changed. Request a new quote for this itinerary.")
        offer = next((offer for offer in plan.hotels if offer.id == quote.offer_id), None)
        if offer is None:
            raise BookingError("The hotel offer is no longer in this trip.")
        async with asyncio.timeout(self.settings.tool_timeout_seconds):
            refreshed = await create_provider(plan.request, self.settings).refresh_offer(offer)
        if not refreshed.available or refreshed.expires_at <= utcnow() or digest({"owner": owner, **snapshot(plan, refreshed)}) != fingerprint:
            raise BookingError("The offer changed. Request and approve a new quote.")
        try:
            return await self._http("POST", "/reservations", json={"owner": owner, "quote_id": quote_id, "approved": True})
        except (httpx.TimeoutException, TimeoutError):
            # A timed-out POST might have committed; reconcile rather than submit again.
            result = await self._http("GET", f"/reservations/{quote_id}", params={"owner": owner})
            if result:
                return result
            raise BookingError("Reservation status is unknown. Check again before requesting another booking.") from None
