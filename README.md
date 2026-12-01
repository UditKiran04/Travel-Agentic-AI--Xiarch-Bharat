# Roam travel assistant

A local travel workspace built with Python Deep Agents, MCP, FastAPI, React, and TypeScript. It shows an itinerary, day-by-day map, attraction cards, hotel offers, a budget, and streamed planning progress.

**Every booking is simulated.** No hotel is reserved and no payment is taken.

## Run locally

Requires Python 3.11–3.14, `uv`, and Node.js 24. Run from the repository root in Linux/macOS or WSL:

```sh
cp .env.example .env
uv sync
uv run uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

In another terminal:

```sh
cd frontend
npm ci
npm run dev
```

Open **http://127.0.0.1:5173**. The backend documentation is at **http://127.0.0.1:8000/docs**. Keep both processes running. The default Jaipur/INR demo needs no credentials. It uses synthetic hotel offers and illustrative attraction prices, opening hours, and straight-line route estimates. It does not invoke an LLM. Map tiles require internet; the itinerary remains available when tiles fail.

If Vite prints another port, such as `5174`, open that URL. The API proxy preserves the frontend host so the origin check recognises same-origin requests on that port. If you call the backend directly from a separate frontend origin, set `FRONTEND_ORIGIN` in `.env` to that exact scheme, host, and port, then restart the backend. Both `localhost` and `127.0.0.1` are accepted for a configured loopback origin.

For live Deep Agents planning, follow [provider setup](docs/providers.md): configure model credentials, two Google Maps keys, a hotel MCP/provider account, and `mcp.json`. The UI exposes live mode when these prerequisites are present; startup detection does not certify provider connectivity. Live failures return explicit errors and never substitute fixture data. Native Windows users should adapt the shell commands and MCP Python executable paths as described in that guide.

Gemini runs through **Vertex AI**. Put your key in `.env` as `VERTEX_API_KEY=...` and set `MODEL=google_genai:gemini-3.5-flash`. Express-mode keys need no project setting; for project-scoped access set `GOOGLE_CLOUD_PROJECT` and `GOOGLE_CLOUD_LOCATION`. Run `uv sync` after upgrading, then restart the backend. Never put the Vertex key in frontend code.

## Try the workflow

1. Choose future dates, a budget, interests, pace, and travel mode. End date means hotel checkout; a three-night stay has four itinerary days.
2. Select **Plan my trip**. The action checklist appears before tool progress and the final result.
3. Select a day or map marker. Review sources, routes, the hotel shortlist, and excluded costs.
4. Add/remove attractions, choose a hotel, or request a revision such as “Find a cheaper hotel” or “Make it less busy.” Demo chat supports these bounded revisions; use the form for dates, destination, or party changes.
5. Select an agent booking action, inspect the simulated quote, and approve or reject it. Approvals expire and are invalidated by itinerary or offer changes.
6. Use the demo failure selector to inject a hotel timeout, maps timeout, or malformed response and observe one bounded retry.

Provider-returned booking links open the provider website. They are independent of the app's dummy booking action. Demo hotels do not have real booking links.

## Architecture

```mermaid
flowchart TD
    UI[React: chat, map, itinerary, attractions, hotels] --> API[FastAPI: session and streaming API]
    API --> Coordinator[Deep Agents coordinator]
    Coordinator --> Hotels[Read-only hotel specialist]
    Coordinator --> Places[Read-only attraction specialist]
    Hotels --> HotelMCP[Configured hotel MCP]
    Places --> MapsMCP[Configured maps MCP]
    Coordinator --> Compiler[Grounded plan compiler and validators]
    Compiler --> MapsMCP
    Compiler --> UI
    API --> SQLite[SQLite trips, quotes and checkpoints]
    UI --> Quote[Booking agent prepares dummy quote]
    Quote --> Dummy[Dummy booking HTTP API]
    Dummy --> Approval[User reviews exact quote]
    Approval --> Refresh[Recheck offer, expiry and trip]
    Refresh --> Dummy
```

The live specialists keep detailed provider responses out of the coordinator's context and have only their own read tools. The model selects verified IDs; backend code owns factual metadata, route durations, budget arithmetic, and validation. The coordinator cannot execute shell commands, access filesystem tools, or book hotels. SQLite checkpoints isolate live runs by trip ID. `AGENT_STRATEGY=single` enables the comparison baseline; `specialists` is the default.

The dummy provider is a separate FastAPI application called with `httpx.ASGITransport`, so HTTP schemas, authentication, errors, and state transitions execute without an extra service process. Its mounted `/api/dummy-bookings` routes require an internal token. Browser clients use the public quote/decision endpoints; they never receive that token. Only the live booking agent uses a model to request a quote; demo mode calls the same dummy API deterministically. The backend performs the approved confirmation as a controlled action.

## Guardrails

- Validate stay length, future dates, guests, rooms, currency, finite costs, and coordinates.
- Use administrator-configured MCP connections and read-tool allowlists. Research agents cannot reserve, pay, execute code, or read local files.
- Treat provider descriptions as untrusted data; compile only verified IDs and source facts.
- Bound model calls, tool calls, retries, and run duration. Retry transient reads once; report partial results explicitly.
- Isolate trips and bookings with anonymous HttpOnly session cookies; reject cross-origin writes.
- Require offer-specific approval, refresh before confirmation, reject stale/changed offers, and reconcile duplicate/timeout submissions.
- Keep credentials server-side. Tracing is disabled unless configured; do not put payment information in chat.

This is a local assignment application. It has no real payment processing, account login, flight booking, or production deployment configuration.

## Verify

```sh
uv run pytest -q
PYTHONPATH=backend uv run python evals/run.py
cd frontend
npm run build
```

With backend and frontend running, browser checks use the actual API:

```sh
cd frontend
npx playwright install chromium
npm run test:e2e
```

The browser script checks planning, map selection, day filters, attraction changes, hotel changes, chat revisions, simulated booking, and mobile overflow. It replaces only third-party font/tile asset requests, never backend responses. CI includes the same checks.

See [evaluation instructions and live baseline comparison](evals/README.md), [the recorded demo report](evals/results/demo.json), and [the one-page design write-up](docs/write-up.md). Sample transcripts:

- [Successful trip](docs/transcripts/balanced-trip.json)
- [Induced timeout and recovery](docs/transcripts/hotel-timeout.json)
- [Approved dummy booking](docs/transcripts/approved-dummy-booking.json)

The recorded demo report passes 30/30 scenarios. In the implementation sandbox, backend checks passed and the frontend built. Three live SDK integration cases were skipped because network restrictions prevented installing Deep Agents/MCP. External APIs and live model quality were not verified without credentials. Browser execution was blocked by prohibited localhost binding. A skip or successful fixture run is not a live-integration result.

## Source history

The original workspace mounted `.git` read-only. Separate implementation commits are preserved in `travel-assistant.bundle`, without modifying that protected directory. To review the history in a normal checkout:

```sh
git clone travel-assistant.bundle ../travel-assistant-review
git -C ../travel-assistant-review log --oneline
```

The bundle contains source and commits, excluding local credentials, runtime databases, dependency directories, and build artifacts.
