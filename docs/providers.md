# Providers and MCP configuration

The app has two explicit modes. Demo mode uses local Jaipur fixtures in INR and needs no keys. Live mode uses configured MCP tools and never falls back to those fixtures. All hotel reservations use the separate dummy booking API, in both modes.

## Live setup

Run commands from the repository root on Linux/macOS:

```sh
uv sync
cp .env.example .env
cp mcp.example.json mcp.json
```

Fill these values in `.env`:

| Variable | Purpose |
| --- | --- |
| `VERTEX_API_KEY` | Vertex AI API key for Gemini; used only on the backend |
| `MODEL` | Defaults to `google_genai:gemini-3.5-flash`; choose a Gemini model enabled for your Vertex AI key |
| `GOOGLE_CLOUD_PROJECT` | Optional for Express mode; your project ID for project-scoped access |
| `GOOGLE_CLOUD_LOCATION` | Vertex AI location when a project is set; defaults to `global` |
| `GOOGLE_MAPS_API_KEY` | Server key with Places API (New) and Routes API enabled |
| `GOOGLE_MAPS_BROWSER_KEY` | Separate browser key for Maps JavaScript API, restricted to frontend HTTP referrers |
| `BOOKING_API_TOKEN` | Booking.com Demand API partner token |
| `BOOKING_AFFILIATE_ID` | Your enabled Booking.com affiliate identifier |
| `BOOKING_BASE_URL` | Keep `https://demandapi.booking.com/3.3` for live inventory |

The backend loads `.env`. Secrets are passed to configured subprocesses by environment-variable name, never through browser requests or command arguments. The bundled config expects all listed hotel-server variables to be populated, including the supplied `BOOKING_BASE_URL` default. On Windows, change each `command` in the JSON to `.venv/Scripts/python.exe`.

Both the coordinator/researchers and booking agent use `langchain-google-genai` with `vertexai=True` and the explicitly supplied Vertex key. Express-mode authentication follows Google's [Vertex AI API-key sample](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/samples/googlegenaisdk-vertexai-express-mode); project-scoped settings follow the [LangChain Vertex AI integration](https://reference.langchain.com/python/langchain-google-genai/chat_models/ChatGoogleGenerativeAI). The app does not switch to the Gemini Developer API based on ambient environment variables. The model key is independent of the Maps server/browser keys.

Booking.com requires [Managed Affiliate Partner access](https://developers.booking.com/demand/docs/getting-started/prerequisites). Creating a key does not grant every account every capability. Confirm your account's enabled search and availability access before trying live mode. For provider sandbox data, use `https://demandapi-sandbox.booking.com/3.3` only when your account supports it; sandbox inventory is simulated and must not be presented as live availability.

The bundled MCP bridge calls:

- Google [Places Text Search (New)](https://developers.google.com/maps/documentation/places/web-service/text-search) for locations and attractions.
- Google [Routes API](https://developers.google.com/maps/documentation/routes/compute_route_directions) for durations, distances, and route geometry.
- Booking.com [accommodation search](https://developers.booking.com/demand/docs/accommodations/search-for-available-properties) and [details](https://developers.booking.com/demand/docs/accommodations/look-accommodation-details) for stay-specific hotel offers.

The `hotels` and `maps` entries use the same read-only bridge with different tool allowlists and credentials. No external reservation or payment endpoint is exposed. Amadeus Self-Service is intentionally excluded: its [official portal](https://developers.amadeus.com/) reports retirement on July 17, 2026.

## Other MCP servers

`mcp.json` is administrator configuration. The model and browser cannot supply server URLs, process commands, credentials, or tool allowlists.

Each capability selects one named server and one allowed tool. Servers may use:

- `stdio`: `command`, `args`, and `env_vars` containing names of required environment variables. The backend adds its package directory to `PYTHONPATH` for the bundled Python servers.
- `streamable_http`: an HTTPS `url` and optional `headers_env`, mapping header names to environment-variable names. Plain HTTP is accepted only for loopback development. Example: `"headers_env": {"Authorization": "TRAVEL_MCP_AUTHORIZATION"}` where the variable contains the full `Bearer …` value.

All four normalized capabilities are required. Tools returning a provider's native schema need a small adapter. For example, Google's [official Maps MCP service](https://developers.google.com/maps/ai/maps-experience-agent-tools/reference/mcp) exposes `search_places` and `compute_routes`; those raw responses do not implement Roam's normalized contract directly. The bundled Google REST bridge supplies this normalization.

## Normalized tool contract

[Backend models](../backend/app/models.py) are the authoritative schemas. Each tool returns JSON directly or under a single `result` key. Errors use `{"error": {"code": "TRANSIENT", "message": "…"}}`; only `TRANSIENT` errors qualify for the agent's one retry.

| Capability | Arguments | Result |
| --- | --- | --- |
| `search_hotels` | `{"request": TripRequest}` | Up to 20 `HotelOffer` objects |
| `search_attractions` | `{"request": TripRequest}` | Up to 40 `Place` objects |
| `route` | `{"origin": Location, "destination": Location, "mode": "walk"\|"drive"\|"transit"}` | One `RouteLeg` |
| `refresh_offer` | `{"offer": HotelOffer}` | The same offer identity, with refreshed price/expiry or `available: false` |

Important field meanings:

- `Location` contains numeric `lat` and `lng` in valid geographic ranges.
- `HotelOffer.total_price` covers the requested rooms and full stay in `currency`; `nightly_price` is the all-room average per night. `nights` must match the request. Include source URL/time, room, cancellation terms, availability, and expiry.
- `Place.estimated_cost` is per adult in the requested currency. The planner multiplies it by the adult count. Google does not supply admission prices: the live bridge uses zero as an unknown-cost placeholder and explicitly labels the omission. It does not mean admission is free.
- `RouteLeg.duration_minutes` and `distance_km` come from the routing provider. `polyline` is a list of `Location` objects. Demo routes have `estimated: true` and contain straight-line geometry, not road directions. The coordinator assigns itinerary endpoint IDs.
- Every result has a `Source` with a label, HTTP(S) URL, and retrieval timestamp. Render the source links with the results.

Responses over 1 MB, malformed schemas, mismatched stay lengths/currencies, and unknown tools are rejected. Credentials and raw transport error text are not sent to users.

## Fixture MCP smoke check

`mcp.demo.json` launches a real stdio MCP server with clearly synthetic data. It verifies the protocol without model or provider credentials. It is not live inventory and is not the application's default demo adapter.

After dependencies are installed, run:

```sh
PYTHONPATH=backend uv run python - <<'PY'
import asyncio
from datetime import date, timedelta
from pathlib import Path
from app.models import TripRequest
from app.providers import MCPProvider

async def main():
    request = TripRequest(destination="Jaipur", start_date=date.today() + timedelta(days=30),
                          end_date=date.today() + timedelta(days=33))
    provider = MCPProvider(Path("mcp.demo.json"), timeout=20)
    offers = await provider.search_hotels(request)
    places = await provider.search_attractions(request)
    route = await provider.route(places[0].location, places[1].location, "drive")
    print({"fixture_only": True, "hotels": len(offers), "attractions": len(places),
           "route_estimated": route.estimated})

asyncio.run(main())
PY
```

The provider tests also contain a stdio roundtrip covering hotel search, attractions, routes, and offer refresh. That test skips when the MCP SDK is unavailable; a skip does not verify the protocol. Never use the fixture config to claim a live-data demonstration.

## Price and availability limits

Hotel rankings compare only retrieved offers, not the entire market. Rates depend on stay dates, rooms, adults, actual `booker_country`, and provider account eligibility. The app does not assume currency conversion or missing hotel prices. Booking.com review scores are normalized from a 10-point scale to the UI's 5-point scale.

Search availability can change immediately. The bridge refreshes the selected property's current search offer and refuses identity changes; its 15-minute local expiry is not a supplier price guarantee. The separate dummy booking flow refreshes again and requires approval of the exact displayed quote. Replacing the dummy API with real reservations would additionally require the provider's [current availability and order-preview flow](https://developers.booking.com/demand/docs/accommodations/v3.3/accommodation-tutorial).

Admission, food, and transport spending are incomplete estimates. Opening hours may be missing or change for holidays. A valid structured itinerary is not a promise of availability or a complete final cost. Keep those gaps visible in the plan's warnings and assumptions.
