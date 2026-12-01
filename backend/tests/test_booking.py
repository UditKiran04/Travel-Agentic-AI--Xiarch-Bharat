import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import httpx
import pytest

from app.agent import TravelPlanner
from app.booking import BookingError, BookingService
from app.config import Settings
from app.dummy_booking_api import create_dummy_api
from app.models import BookingConfirmation, TripRequest, utcnow
from app.providers import DemoProvider
from app.storage import Store


@pytest.fixture
def booking_context(tmp_path):
    settings = Settings(database_path=tmp_path / "booking.sqlite")
    store = Store(settings.database_path)
    request = TripRequest(destination="Jaipur", start_date=date.today() + timedelta(days=10), end_date=date.today() + timedelta(days=12))

    async def emit(_):
        pass

    plan = asyncio.run(TravelPlanner(settings, DemoProvider(request)).plan(request, emit))
    owner = "owner-one"
    store.save_trip(owner, plan)
    api = create_dummy_api(store, "internal-test-token")
    return BookingService(settings, store, api, "internal-test-token"), store, owner, plan, api


def test_rejected_quote_cannot_be_approved(booking_context):
    service, store, owner, plan, _ = booking_context
    async def scenario():
        quote = await service.prepare(owner, plan, plan.selected_hotel_id)
        rejected = await service.decide(owner, quote.id, "reject")
        assert rejected.status == "rejected"
        with pytest.raises(BookingError, match="rejected"):
            await service.decide(owner, quote.id, "approve")
        assert store.confirmation(quote.id) is None
    asyncio.run(scenario())


def test_expired_quote_cannot_be_approved(booking_context):
    service, store, owner, plan, _ = booking_context
    async def scenario():
        quote = await service.prepare(owner, plan, plan.selected_hotel_id)
        quote.expires_at = utcnow() - timedelta(seconds=1)
        store.update_quote(quote)
        with pytest.raises(BookingError, match="expired"):
            await service.decide(owner, quote.id, "approve")
        assert store.confirmation(quote.id) is None
    asyncio.run(scenario())


def test_changed_trip_invalidates_existing_approval_quote(booking_context):
    service, store, owner, plan, _ = booking_context
    async def scenario():
        quote = await service.prepare(owner, plan, plan.selected_hotel_id)
        revised = plan.model_copy(deep=True)
        revised.summary = "A revised itinerary"
        store.save_trip(owner, revised)
        with pytest.raises(BookingError, match="trip changed"):
            await service.decide(owner, quote.id, "approve")
        assert store.confirmation(quote.id) is None
    asyncio.run(scenario())


def test_changed_provider_price_requires_new_quote(booking_context, monkeypatch):
    service, store, owner, plan, _ = booking_context
    async def scenario():
        quote = await service.prepare(owner, plan, plan.selected_hotel_id)
        class ChangedProvider:
            async def refresh_offer(self, offer):
                return offer.model_copy(update={"total_price": offer.total_price + 100})
        monkeypatch.setattr("app.booking.create_provider", lambda *_: ChangedProvider())
        with pytest.raises(BookingError, match="offer changed"):
            await service.decide(owner, quote.id, "approve")
        assert store.confirmation(quote.id) is None
        with pytest.raises(BookingError, match="offer changed"):
            await service.prepare(owner, plan, plan.selected_hotel_id)
    asyncio.run(scenario())


def test_expired_refreshed_offer_is_not_booked(booking_context, monkeypatch):
    service, store, owner, plan, _ = booking_context
    async def scenario():
        quote = await service.prepare(owner, plan, plan.selected_hotel_id)
        class ExpiredProvider:
            async def refresh_offer(self, offer):
                return offer.model_copy(update={"expires_at": utcnow() - timedelta(seconds=1)})
        monkeypatch.setattr("app.booking.create_provider", lambda *_: ExpiredProvider())
        with pytest.raises(BookingError, match="expired|available|changed"):
            await service.decide(owner, quote.id, "approve")
        assert store.confirmation(quote.id) is None
    asyncio.run(scenario())


def test_duplicate_approvals_create_one_reservation(booking_context):
    service, store, owner, plan, _ = booking_context
    async def scenario():
        quote = await service.prepare(owner, plan, plan.selected_hotel_id)
        confirmations = await asyncio.gather(*(service.decide(owner, quote.id, "approve") for _ in range(3)))
        assert len({item["reference"] if isinstance(item, dict) else item.reference for item in confirmations}) == 1
        with store.connection() as db:
            assert db.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1
    asyncio.run(scenario())


def test_timeout_after_reservation_commit_reconciles_without_resubmitting(booking_context, monkeypatch):
    service, store, owner, plan, _ = booking_context
    async def scenario():
        quote = await service.prepare(owner, plan, plan.selected_hotel_id)
        original = service._http
        posts = 0
        async def timeout_after_commit(method, path, **kwargs):
            nonlocal posts
            result = await original(method, path, **kwargs)
            if method == "POST" and path == "/reservations":
                posts += 1
                raise httpx.ReadTimeout("Injected response timeout")
            return result
        monkeypatch.setattr(service, "_http", timeout_after_commit)
        confirmation = await service.decide(owner, quote.id, "approve")
        assert confirmation["reference"].startswith("SIM-")
        assert posts == 1
        assert store.confirmation(quote.id) is not None
    asyncio.run(scenario())


def test_direct_dummy_api_call_requires_internal_auth_and_explicit_approval(booking_context):
    service, store, owner, plan, api = booking_context
    async def scenario():
        quote = await service.prepare(owner, plan, plan.selected_hotel_id)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url="http://dummy") as http:
            body = {"owner": owner, "quote_id": quote.id, "approved": True}
            assert (await http.post("/reservations", json=body)).status_code == 403
            body["approved"] = False
            assert (await http.post("/reservations", json=body, headers={"X-Dummy-Token": "internal-test-token"})).status_code == 409
        assert store.confirmation(quote.id) is None
    asyncio.run(scenario())


def test_store_serializes_concurrent_approval_and_rejection(booking_context):
    service, store, owner, plan, _ = booking_context
    quote = asyncio.run(service.prepare(owner, plan, plan.selected_hotel_id))
    _, fingerprint, _ = store.get_quote(owner, quote.id)
    confirmation = BookingConfirmation(id="test-confirmation", quote_id=quote.id, reference="SIM-TEST")
    def approve():
        try:
            return store.confirm(owner, quote.id, fingerprint, confirmation)
        except ValueError:
            return None
    def reject():
        try:
            return store.reject(owner, quote.id)
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = [future.result() for future in [executor.submit(approve), executor.submit(reject)]]
    final_quote = store.get_quote(owner, quote.id)[0]
    assert sum(result is not None for result in results) == 1
    assert final_quote.status in {"confirmed", "rejected"}
    assert (store.confirmation(quote.id) is not None) == (final_quote.status == "confirmed")
