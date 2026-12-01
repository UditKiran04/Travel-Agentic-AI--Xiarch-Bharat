import asyncio
import contextlib
import importlib.util
import logging
import re
import secrets
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from app.agent import PlanningError, TravelPlanner
from app.booking import BookingError, BookingService
from app.config import Settings, settings
from app.dummy_booking_api import create_dummy_api
from app.guardrails import PlanValidationError, validate_plan
from app.models import BookingDecision, BookingRequest, ProgressEvent, RevisionRequest, TripRequest
from app.providers import ProviderError, create_provider
from app.storage import Store

logger = logging.getLogger("roam")


def create_app(config: Settings | None = None) -> FastAPI:
    config = config or settings
    store = Store(config.database_path)
    app = FastAPI(title="Roam travel assistant", version="0.1.0")
    app.state.store = store
    app.state.settings = config
    token = secrets.token_hex(32)
    dummy = create_dummy_api(store, token)
    booking = BookingService(config, store, dummy, token)
    app.state.booking = booking
    app.mount("/api/dummy-bookings", dummy)
    origins = {config.frontend_origin.rstrip("/")}
    frontend = urlsplit(config.frontend_origin)
    if frontend.hostname in {"localhost", "127.0.0.1"}:
        alias = "localhost" if frontend.hostname == "127.0.0.1" else "127.0.0.1"
        port = f":{frontend.port}" if frontend.port is not None else ""
        origins.add(f"{frontend.scheme}://{alias}{port}")
    origins = sorted(origins)
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True,
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
    active: set[str] = set()

    @app.middleware("http")
    async def anonymous_session(request: Request, call_next):
        if request.method == "POST" and request.headers.get("origin") not in [None, *origins, str(request.base_url).rstrip("/")]:
            return JSONResponse({"detail": "This origin cannot modify trips."}, status_code=403)
        if int(request.headers.get("content-length", "0")) > 32_768:
            return JSONResponse({"detail": "Request is too large."}, status_code=413)
        session = request.cookies.get("roam_session", "")
        new_session = not re.fullmatch(r"[0-9a-f]{64}", session)
        if new_session:
            session = secrets.token_hex(32)
        request.state.owner = session
        response = await call_next(request)
        if new_session:
            response.set_cookie("roam_session", session, httponly=True, samesite="lax",
                                secure=request.url.scheme == "https", max_age=60 * 60 * 24 * 7)
        return response

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        return JSONResponse({"detail": "Trip or booking not found."}, status_code=404)

    @app.exception_handler(BookingError)
    async def booking_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(ProviderError)
    async def provider_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=503)

    @app.exception_handler(TimeoutError)
    async def provider_timeout(request, exc):
        return JSONResponse({"detail": "The travel provider timed out. Retry the read or check reservation status before submitting again."}, status_code=503)

    @app.get("/api/health")
    async def health():
        return {"status": "ok", "booking": "simulation_only"}

    @app.get("/api/config")
    async def configuration():
        model_available = all(importlib.util.find_spec(module) is not None for module in ("deepagents", "langchain_google_genai"))
        key_available = bool(config.vertex_api_key.get_secret_value().strip())
        configured = config.mcp_config_path.exists()
        available = model_available and key_available and configured and bool(config.google_maps_browser_key)
        return {"demo_available": config.demo_enabled, "live_available": available,
                "live_reason": "" if available else "Live mode needs Deep Agents, the Google GenAI integration, VERTEX_API_KEY, mcp.json, and a browser maps key. See README.",
                "google_maps_browser_key": config.google_maps_browser_key}

    def stream(owner: str, trip_request: TripRequest, previous=None):
        if trip_request.mode == "demo" and not config.demo_enabled:
            raise HTTPException(403, "Demo mode is disabled.")
        if owner in active:
            raise HTTPException(409, "A trip is already being planned in this session.")
        active.add(owner)

        async def events():
            queue: asyncio.Queue = asyncio.Queue(maxsize=128)

            async def emit(event: ProgressEvent):
                await queue.put(event)

            async def run():
                try:
                    provider = create_provider(trip_request, config)
                    plan = await TravelPlanner(config, provider).plan(trip_request, emit, previous)
                    plan.warnings = list(dict.fromkeys([*plan.warnings, *validate_plan(plan)]))
                    store.save_trip(owner, plan)
                    await emit(ProgressEvent(type="plan", message="Your travel plan is ready.", data=plan.model_dump(mode="json")))
                    logger.info("trip_complete mode=%s days=%d", plan.mode, len(plan.days))
                except (ProviderError, PlanningError, PlanValidationError) as exc:
                    await emit(ProgressEvent(type="error", message=str(exc), data={"detail": str(exc)}))
                except (TimeoutError, asyncio.TimeoutError):
                    await emit(ProgressEvent(type="error", message="Planning timed out. Try a shorter trip.", data={"detail": "Run time limit reached."}))
                except ImportError:
                    await emit(ProgressEvent(type="error", message="Live agent dependencies are missing. Run uv sync.", data={"detail": "Missing live dependencies."}))
                except Exception as exc:
                    logger.error("planning_failed type=%s", type(exc).__name__)
                    await emit(ProgressEvent(type="error", message="The trip could not be completed. Please try again.", data={"detail": "Planning failed."}))
                finally:
                    await queue.put(None)

            task = asyncio.create_task(run())
            try:
                while True:
                    event = await queue.get()
                    if event is None:
                        break
                    yield f"data: {event.model_dump_json()}\n\n"
            finally:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                active.discard(owner)

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/trips")
    async def plan(request: Request, body: TripRequest):
        return stream(request.state.owner, body)

    @app.get("/api/trips/{trip_id}")
    async def get_trip(request: Request, trip_id: str):
        return store.get_trip(request.state.owner, trip_id)

    @app.post("/api/trips/{trip_id}/revise")
    async def revise(request: Request, trip_id: str, body: RevisionRequest):
        previous = store.get_trip(request.state.owner, trip_id)
        known_places = {place.id for place in previous.places}
        if not set([*body.excluded_place_ids, *body.included_place_ids]) <= known_places:
            raise HTTPException(422, "Choose attractions from this trip.")
        if body.hotel_offer_id and body.hotel_offer_id not in {hotel.id for hotel in previous.hotels}:
            raise HTTPException(422, "Choose a hotel from this trip.")
        excluded = (set(previous.request.excluded_place_ids) | set(body.excluded_place_ids)) - set(body.included_place_ids)
        included = (set(previous.request.included_place_ids) | set(body.included_place_ids)) - set(body.excluded_place_ids)
        values = {**previous.request.model_dump(), "message": body.message, "simulate_failure": None,
                  "excluded_place_ids": sorted(excluded), "included_place_ids": sorted(included),
                  "selected_hotel_id": body.hotel_offer_id or (None if body.message.strip() else previous.selected_hotel_id)}
        return stream(request.state.owner, TripRequest.model_validate(values), previous)

    @app.post("/api/trips/{trip_id}/bookings/quote")
    async def quote(request: Request, trip_id: str, body: BookingRequest):
        plan = store.get_trip(request.state.owner, trip_id)
        return await booking.prepare(request.state.owner, plan, body.offer_id)

    @app.post("/api/bookings/{quote_id}/decision")
    async def decision(request: Request, quote_id: str, body: BookingDecision):
        try:
            return await booking.decide(request.state.owner, quote_id, body.decision)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    return app


app = create_app()
