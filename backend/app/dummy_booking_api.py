import secrets
from datetime import timedelta

from fastapi import Depends, FastAPI, Header, HTTPException

from app.models import BookingConfirmation, BookingQuote, Model, new_id, utcnow
from app.storage import Store


class QuotePayload(Model):
    owner: str
    quote: BookingQuote
    fingerprint: str
    trip_fingerprint: str


class ReservationPayload(Model):
    owner: str
    quote_id: str
    approved: bool


def create_dummy_api(store: Store, token: str) -> FastAPI:
    async def authenticate(x_dummy_token: str = Header(default="")):
        if not secrets.compare_digest(x_dummy_token, token):
            raise HTTPException(403, "Internal simulated booking API.")

    api = FastAPI(title="Roam simulated booking provider", dependencies=[Depends(authenticate)])

    @api.post("/quotes", response_model=BookingQuote)
    async def quote(payload: QuotePayload):
        if payload.quote.expires_at <= utcnow() or payload.quote.expires_at > utcnow() + timedelta(minutes=16):
            raise HTTPException(409, "Invalid quote expiry.")
        store.get_trip(payload.owner, payload.quote.trip_id)
        store.save_quote(payload.owner, payload.quote, payload.fingerprint, payload.trip_fingerprint)
        return payload.quote

    @api.post("/reservations", response_model=BookingConfirmation)
    async def reserve(payload: ReservationPayload):
        if not payload.approved:
            raise HTTPException(409, "Explicit approval is required.")
        quote, fingerprint, _ = store.get_quote(payload.owner, payload.quote_id)
        confirmation = BookingConfirmation(id=new_id(), quote_id=quote.id,
                                           reference=f"SIM-{secrets.token_hex(4).upper()}")
        try:
            return store.confirm(payload.owner, quote.id, fingerprint, confirmation)
        except (ValueError, KeyError) as exc:
            raise HTTPException(409, str(exc)) from None

    @api.get("/reservations/{quote_id}")
    async def status(quote_id: str, owner: str):
        store.get_quote(owner, quote_id)
        return store.confirmation(quote_id)

    return api
