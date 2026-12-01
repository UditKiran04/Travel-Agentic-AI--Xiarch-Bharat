import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CalendarDays,
  Check,
  CheckCircle2,
  ChevronDown,
  Clock3,
  Compass,
  Download,
  ExternalLink,
  Hotel,
  Landmark,
  LoaderCircle,
  MapPin,
  Plus,
  Send,
  ShieldCheck,
  Sparkles,
  UsersRound,
  Wallet,
  X,
} from "lucide-react";
import { request, streamPlan } from "./api";
import TripMap from "./TripMap";
import type {
  AppConfig,
  BookingConfirmation,
  BookingQuote,
  DayPlan,
  HotelOffer,
  Place,
  ProgressEvent,
  RevisionRequest,
  TripPlan,
  TripRequest,
} from "./types";

const interestOptions = [
  "culture",
  "food",
  "architecture",
  "nature",
  "shopping",
];
const futureDate = (offset: number) => {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
};
const initialRequest: TripRequest = {
  destination: "Jaipur",
  start_date: futureDate(30),
  end_date: futureDate(33),
  adults: 2,
  rooms: 1,
  budget_total: 30000,
  currency: "INR",
  interests: ["culture", "food"],
  pace: "balanced",
  transport: "drive",
  message: "",
  mode: "demo",
  booker_country: "IN",
  simulate_failure: null,
};
export const money = (value: number, currency: string) => {
  try {
    return new Intl.NumberFormat("en", {
      style: "currency",
      currency,
      maximumFractionDigits: 0,
    }).format(value);
  } catch {
    return `${currency} ${Math.round(value).toLocaleString()}`;
  }
};
const dateLabel = (
  value: string,
  options: Intl.DateTimeFormatOptions = { month: "short", day: "numeric" },
) => new Date(`${value}T12:00:00`).toLocaleDateString("en", options);
const messageOf = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Something went wrong. Please try again.";
const isSafeUrl = (url: string | null): url is string =>
  !!url && /^https?:\/\//i.test(url);

export default function App() {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [form, setForm] = useState<TripRequest>(initialRequest);
  const [plan, setPlan] = useState<TripPlan | null>(null);
  const [events, setEvents] = useState<ProgressEvent[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [activeDay, setActiveDay] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [view, setView] = useState<"itinerary" | "hotels" | "attractions">(
    "itinerary",
  );
  const [revision, setRevision] = useState("");
  const [quote, setQuote] = useState<BookingQuote | null>(null);
  const [confirmation, setConfirmation] = useState<BookingConfirmation | null>(
    null,
  );
  const [bookingBusy, setBookingBusy] = useState(false);
  const [bookingError, setBookingError] = useState("");
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    request<AppConfig>("/api/config")
      .then((result) => {
        setConfig(result);
        if (!result.demo_available && result.live_available)
          setForm((previous) => ({ ...previous, mode: "live" }));
      })
      .catch(() =>
        setError(
          "Cannot reach the travel service. Start the backend and refresh this page.",
        ),
      );
    return () => abortRef.current?.abort();
  }, []);

  const update = <K extends keyof TripRequest>(key: K, value: TripRequest[K]) =>
    setForm((previous) => ({ ...previous, [key]: value }));
  const run = async (path: string, body: TripRequest | RevisionRequest) => {
    setBusy(true);
    setError("");
    setEvents([]);
    setConfirmation(null);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await streamPlan(
        path,
        body,
        (event) => {
          setEvents((previous) => [...previous.slice(-39), event]);
          if (event.type === "plan") {
            const result = event.data as unknown as TripPlan;
            setPlan(result);
            setActiveDay(0);
            setSelectedId(null);
            setForm(result.request);
          }
        },
        controller.signal,
      );
    } catch (cause) {
      setError(
        controller.signal.aborted
          ? "Planning cancelled. You can update your preferences and try again."
          : messageOf(cause),
      );
    } finally {
      setBusy(false);
      abortRef.current = null;
    }
  };
  const revise = async (body: RevisionRequest) => {
    if (!plan || busy) return;
    await run(`/api/trips/${plan.id}/revise`, body);
  };
  const book = async (hotel: HotelOffer) => {
    if (!plan) return;
    setBookingBusy(true);
    setBookingError("");
    setConfirmation(null);
    try {
      setQuote(
        await request<BookingQuote>(`/api/trips/${plan.id}/bookings/quote`, {
          offer_id: hotel.id,
        }),
      );
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBookingBusy(false);
    }
  };
  const decide = async (decision: "approve" | "reject") => {
    if (!quote) return;
    setBookingBusy(true);
    setBookingError("");
    try {
      const result = await request<BookingConfirmation | BookingQuote>(
        `/api/bookings/${quote.id}/decision`,
        { decision },
      );
      if (decision === "approve")
        setConfirmation(result as BookingConfirmation);
      setQuote(null);
    } catch (cause) {
      setBookingError(messageOf(cause));
    } finally {
      setBookingBusy(false);
    }
  };
  const download = () => {
    if (!plan) return;
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(plan, null, 2)], { type: "application/json" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = `roam-${plan.destination.toLowerCase().replace(/\W+/g, "-")}.json`;
    link.click();
    URL.revokeObjectURL(url);
  };
  const scheduled = new Set(
    plan?.days.flatMap((day) =>
      day.activities.map((activity) => activity.place_id),
    ) ?? [],
  );
  const day = plan?.days[activeDay];
  const displayedMode = plan?.mode ?? form.mode;

  return (
    <div className="app-shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Roam home">
          <Compass size={31} strokeWidth={1.8} />
          <span>
            roam<span className="brand-period">.</span>
          </span>
        </a>
        <span className="topbar-caption">Less planning. More possibility.</span>
        <span className={`mode-badge ${displayedMode}`}>
          <span className="mode-indicator" />
          {displayedMode === "demo" ? "Demo workspace" : "Live research"}
        </span>
      </header>
      <div className="workspace">
        <aside className="sidebar">
          <div className="sidebar-heading">
            <div className="eyebrow">THE START OF SOMETHING GOOD</div>
            <h1>Where to next?</h1>
            <p>A few details. A trip that feels like you.</p>
          </div>
          <form
            className="preferences"
            onSubmit={(event) => {
              event.preventDefault();
              void run("/api/trips", form);
            }}
          >
            <fieldset disabled={busy || !config}>
              <label className="field-label" htmlFor="destination">
                Destination
              </label>
              <div className="input-with-icon">
                <MapPin size={17} />
                <input
                  id="destination"
                  required
                  minLength={2}
                  maxLength={120}
                  value={form.destination}
                  onChange={(event) =>
                    update("destination", event.target.value)
                  }
                  placeholder="A city you want to explore"
                />
              </div>
              <div className="field-row">
                <label>
                  Check in
                  <input
                    type="date"
                    required
                    min={futureDate(0)}
                    value={form.start_date}
                    onChange={(event) =>
                      update("start_date", event.target.value)
                    }
                  />
                </label>
                <label>
                  Check out
                  <input
                    type="date"
                    required
                    min={form.start_date}
                    value={form.end_date}
                    onChange={(event) => update("end_date", event.target.value)}
                  />
                </label>
              </div>
              <div className="field-row">
                <label>
                  Adults
                  <input
                    type="number"
                    required
                    min={1}
                    max={8}
                    value={form.adults}
                    onChange={(event) =>
                      update("adults", Number(event.target.value))
                    }
                  />
                </label>
                <label>
                  Rooms
                  <input
                    type="number"
                    required
                    min={1}
                    max={4}
                    value={form.rooms}
                    onChange={(event) =>
                      update("rooms", Number(event.target.value))
                    }
                  />
                </label>
              </div>
              <div className="budget-label">
                <label className="field-label" htmlFor="budget">
                  Total trip budget
                </label>
                <select
                  aria-label="Currency"
                  value={form.currency}
                  onChange={(event) => update("currency", event.target.value)}
                >
                  <option>INR</option>
                  <option>EUR</option>
                  <option>USD</option>
                  <option>GBP</option>
                </select>
              </div>
              <div className="input-with-icon">
                <Wallet size={17} />
                <input
                  id="budget"
                  type="number"
                  required
                  min={1}
                  max={10000000}
                  value={form.budget_total}
                  onChange={(event) =>
                    update("budget_total", Number(event.target.value))
                  }
                />
              </div>
              <span className="input-hint">
                For all travellers, including the hotel stay.
              </span>
              <div className="field-label interests-label">
                Make it your kind of trip
              </div>
              <div className="interest-chips">
                {interestOptions.map((interest) => (
                  <button
                    key={interest}
                    type="button"
                    className={`interest-chip ${form.interests.includes(interest) ? "chosen" : ""}`}
                    aria-pressed={form.interests.includes(interest)}
                    onClick={() =>
                      update(
                        "interests",
                        form.interests.includes(interest)
                          ? form.interests.filter((item) => item !== interest)
                          : [...form.interests, interest],
                      )
                    }
                  >
                    {form.interests.includes(interest) && <Check size={13} />}
                    {interest}
                  </button>
                ))}
              </div>
              <div className="field-row">
                <label>
                  Your pace
                  <div className="select-wrap">
                    <select
                      value={form.pace}
                      onChange={(event) =>
                        update(
                          "pace",
                          event.target.value as TripRequest["pace"],
                        )
                      }
                    >
                      <option value="relaxed">Relaxed</option>
                      <option value="balanced">Balanced</option>
                      <option value="packed">Packed</option>
                    </select>
                    <ChevronDown size={14} />
                  </div>
                </label>
                <label>
                  Getting around
                  <div className="select-wrap">
                    <select
                      value={form.transport}
                      onChange={(event) =>
                        update(
                          "transport",
                          event.target.value as TripRequest["transport"],
                        )
                      }
                    >
                      <option value="drive">Drive</option>
                      <option value="walk">Walk</option>
                      <option value="transit">Transit</option>
                    </select>
                    <ChevronDown size={14} />
                  </div>
                </label>
              </div>
              <label className="field-label" htmlFor="trip-notes">
                Anything else?
              </label>
              <textarea
                id="trip-notes"
                rows={2}
                maxLength={2000}
                value={form.message}
                onChange={(event) => update("message", event.target.value)}
                placeholder="A love of street food, a slower morning…"
              />
              <details className="workspace-options">
                <summary>
                  Workspace options
                  <ChevronDown size={14} />
                </summary>
                <label>
                  Data mode
                  <div className="select-wrap">
                    <select
                      value={form.mode}
                      onChange={(event) =>
                        setForm((previous) => ({
                          ...previous,
                          mode: event.target.value as TripRequest["mode"],
                          simulate_failure: null,
                        }))
                      }
                    >
                      <option value="demo" disabled={!config?.demo_available}>
                        Jaipur demo
                      </option>
                      <option value="live" disabled={!config?.live_available}>
                        Live research
                      </option>
                    </select>
                    <ChevronDown size={14} />
                  </div>
                </label>
                {!config?.live_available && (
                  <p className="input-hint">
                    {config?.live_reason || "Checking live availability…"}
                  </p>
                )}
                {form.mode === "live" && (
                  <label>
                    Booker country (2-letter code)
                    <input
                      required
                      pattern="[A-Z]{2}"
                      maxLength={2}
                      value={form.booker_country}
                      onChange={(event) =>
                        update(
                          "booker_country",
                          event.target.value.toUpperCase(),
                        )
                      }
                    />
                  </label>
                )}
                {form.mode === "demo" && (
                  <label>
                    Try a recovery scenario
                    <div className="select-wrap">
                      <select
                        value={form.simulate_failure ?? ""}
                        onChange={(event) =>
                          update(
                            "simulate_failure",
                            (event.target.value ||
                              null) as TripRequest["simulate_failure"],
                          )
                        }
                      >
                        <option value="">Normal trip</option>
                        <option value="hotel_timeout">
                          Hotel search timeout
                        </option>
                        <option value="maps_timeout">Maps timeout</option>
                        <option value="invalid_response">
                          Invalid provider response
                        </option>
                      </select>
                      <ChevronDown size={14} />
                    </div>
                  </label>
                )}
              </details>
              <button className="primary-button plan-button" type="submit">
                <Sparkles size={17} />
                {plan ? "Create a new plan" : "Plan my trip"}
              </button>
            </fieldset>
          </form>
          {busy && (
            <button
              className="text-button cancel-run"
              onClick={() => abortRef.current?.abort()}
            >
              Cancel planning
            </button>
          )}
          <div className="sidebar-footnote">
            <ShieldCheck size={18} />
            <p>
              You stay in control.
              <br />
              Every simulated booking needs your approval.
            </p>
          </div>
        </aside>
        <main className="main-content">
          <div className="page-heading">
            <div>
              <div className="eyebrow">YOUR TRAVEL WORKSPACE</div>
              <h2>
                {plan
                  ? `A little time in ${plan.destination}.`
                  : "Good trips start with a little curiosity."}
              </h2>
              <p>
                {plan
                  ? `${dateLabel(plan.request.start_date)} – ${dateLabel(plan.request.end_date)} · ${plan.request.adults} adults · ${plan.request.rooms} room${plan.request.rooms > 1 ? "s" : ""}`
                  : "Bring the idea. We’ll help put the pieces together."}
              </p>
            </div>
            {plan && (
              <button
                className="icon-button export-button"
                onClick={download}
                aria-label="Download travel plan JSON"
                title="Download plan JSON"
              >
                <Download size={19} />
              </button>
            )}
          </div>
          <div className={`context-banner ${displayedMode}`}>
            <Compass size={18} />
            <p>
              {displayedMode === "demo" ? (
                <>
                  <strong>A little preview of what’s possible.</strong> Jaipur
                  sample data, estimated routes, and simulated bookings. No live
                  availability or payments.
                </>
              ) : (
                <>
                  <strong>Researching with live travel tools.</strong> Prices
                  and availability can change. All bookings in this workspace
                  are simulated.
                </>
              )}
            </p>
          </div>
          {error && (
            <div className="error-banner" role="alert">
              <AlertTriangle size={18} />
              <p>{error}</p>
              <button
                className="icon-button"
                aria-label="Dismiss error"
                onClick={() => setError("")}
              >
                <X size={17} />
              </button>
            </div>
          )}
          {(events.length > 0 || busy) && (
            <Progress events={events} busy={busy} />
          )}
          {confirmation && (
            <div className="confirmation-banner" role="status">
              <CheckCircle2 size={23} />
              <div>
                <strong>Simulation complete · {confirmation.reference}</strong>
                <p>{confirmation.message}</p>
              </div>
              <button
                className="icon-button"
                aria-label="Dismiss confirmation"
                onClick={() => setConfirmation(null)}
              >
                <X size={17} />
              </button>
            </div>
          )}
          {!plan ? (
            <EmptyState busy={busy} />
          ) : (
            <>
              <div className="trip-intro">
                <p>{plan.summary}</p>
                <div className="trip-meta">
                  <span>
                    <CalendarDays size={15} />
                    {plan.days.length} days
                  </span>
                  <span>
                    <UsersRound size={15} />
                    {plan.request.adults} travellers
                  </span>
                  <span>
                    <Hotel size={15} />
                    {plan.hotels.length} stays to compare
                  </span>
                </div>
              </div>
              <BudgetSummary plan={plan} />
              <div className="trip-toolbar">
                <nav className="view-tabs" aria-label="Trip sections">
                  {(["itinerary", "hotels", "attractions"] as const).map(
                    (tab) => (
                      <button
                        key={tab}
                        className={view === tab ? "active" : ""}
                        aria-current={view === tab ? "page" : undefined}
                        onClick={() => setView(tab)}
                      >
                        {tab === "itinerary"
                          ? "Your itinerary"
                          : tab === "hotels"
                            ? "Places to stay"
                            : "Discover more"}
                        {tab === "hotels" && <span>{plan.hotels.length}</span>}
                      </button>
                    ),
                  )}
                </nav>
                <span className="saved-label">
                  <CheckCircle2 size={14} />
                  Plan ready
                </span>
              </div>
              {view === "itinerary" ? (
                <div className="itinerary-map-grid">
                  <section
                    className="panel itinerary-panel"
                    aria-labelledby="itinerary-title"
                  >
                    <div className="panel-heading">
                      <div>
                        <span className="eyebrow">ONE DAY AT A TIME</span>
                        <h3 id="itinerary-title">A rhythm for your trip</h3>
                      </div>
                      <span className="soft-label">{plan.request.pace}</span>
                    </div>
                    <div className="day-tabs" aria-label="Itinerary day">
                      {plan.days.map((item, index) => (
                        <button
                          key={item.date}
                          className={activeDay === index ? "active" : ""}
                          aria-pressed={activeDay === index}
                          onClick={() => {
                            setActiveDay(index);
                            setSelectedId(null);
                          }}
                        >
                          <span>Day {item.day_number}</span>
                          <small>{dateLabel(item.date)}</small>
                        </button>
                      ))}
                    </div>
                    {day && (
                      <DayTimeline
                        day={day}
                        plan={plan}
                        selectedId={selectedId}
                        onSelect={setSelectedId}
                        onRemove={(id) =>
                          void revise({ excluded_place_ids: [id] })
                        }
                        disabled={busy}
                      />
                    )}
                  </section>
                  <section
                    className="panel map-panel"
                    aria-labelledby="map-title"
                  >
                    <div className="panel-heading">
                      <div>
                        <span className="eyebrow">GET YOUR BEARINGS</span>
                        <h3 id="map-title">Your day, on the map</h3>
                      </div>
                      <MapPin size={19} />
                    </div>
                    <TripMap
                      plan={plan}
                      dayIndex={activeDay}
                      selectedId={selectedId}
                      onSelect={setSelectedId}
                      googleKey={config?.google_maps_browser_key ?? ""}
                    />
                    <div className="map-legend">
                      <span>
                        <i className="legend-dot attraction-dot" />
                        Day’s stops
                      </span>
                      <span>
                        <i className="legend-dot hotel-dot" />
                        Your hotel
                      </span>
                      <span className="route-note">
                        {plan.mode === "demo"
                          ? "Dashed lines: estimated routes"
                          : "Routes from travel tools"}
                      </span>
                    </div>
                  </section>
                </div>
              ) : view === "hotels" ? (
                <section aria-label="Hotel shortlist">
                  <div className="section-heading">
                    <div>
                      <h3>A good place to come back to.</h3>
                      <p>
                        Compare the retrieved offers. Choose a stay to update
                        your route and budget.
                      </p>
                    </div>
                  </div>
                  <div className="hotel-grid">
                    {plan.hotels.map((hotel) => (
                      <HotelCard
                        key={hotel.id}
                        hotel={hotel}
                        rooms={plan.request.rooms}
                        selected={hotel.id === plan.selected_hotel_id}
                        busy={busy || bookingBusy}
                        onSelect={() =>
                          void revise({ hotel_offer_id: hotel.id })
                        }
                        onBook={() => void book(hotel)}
                        onLocate={() => {
                          setView("itinerary");
                          setSelectedId(hotel.id);
                        }}
                      />
                    ))}
                  </div>
                  {!plan.hotels.length && (
                    <p className="no-results">
                      No available hotel offers were returned. Revise your dates
                      or preferences to search again.
                    </p>
                  )}
                </section>
              ) : (
                <section aria-label="Attractions">
                  <div className="section-heading">
                    <div>
                      <h3>Follow your curiosity.</h3>
                      <p>
                        Places from your research. Add a stop or leave a little
                        more room in your day.
                      </p>
                    </div>
                  </div>
                  <div className="attraction-grid">
                    {plan.places.map((place) => (
                      <PlaceCard
                        key={place.id}
                        place={place}
                        live={plan.mode === "live"}
                        scheduled={scheduled.has(place.id)}
                        busy={busy}
                        onToggle={() =>
                          void revise(
                            scheduled.has(place.id)
                              ? { excluded_place_ids: [place.id] }
                              : { included_place_ids: [place.id] },
                          )
                        }
                        onLocate={() => {
                          const index = plan.days.findIndex((item) =>
                            item.activities.some(
                              (activity) => activity.place_id === place.id,
                            ),
                          );
                          if (index >= 0) setActiveDay(index);
                          setSelectedId(place.id);
                          setView("itinerary");
                        }}
                      />
                    ))}
                  </div>
                  {!plan.places.length && (
                    <p className="no-results">
                      No attractions were returned. Try adjusting your
                      interests.
                    </p>
                  )}
                </section>
              )}
              {view === "itinerary" && plan.hotels.length > 0 && (
                <section className="stay-strip">
                  <div className="stay-strip-icon">
                    <Hotel size={23} />
                  </div>
                  <div>
                    <span className="eyebrow">YOUR HOME BASE</span>
                    <strong>
                      {plan.hotels.find(
                        (hotel) => hotel.id === plan.selected_hotel_id,
                      )?.name ?? "Choose a place to stay"}
                    </strong>
                    <p>
                      {plan.hotels.length} hotel offers to compare for your
                      dates
                    </p>
                  </div>
                  <button
                    className="secondary-button"
                    onClick={() => setView("hotels")}
                  >
                    Explore stays
                  </button>
                </section>
              )}
              {(plan.warnings.length > 0 || plan.assumptions.length > 0) && (
                <details className="plan-notes">
                  <summary>
                    <ShieldCheck size={17} />A few things to know
                    <span>
                      {plan.warnings.length + plan.assumptions.length}
                    </span>
                    <ChevronDown size={16} />
                  </summary>
                  <ul>
                    {plan.warnings.map((warning, index) => (
                      <li key={`w${index}`}>{warning}</li>
                    ))}
                    {plan.assumptions.map((assumption, index) => (
                      <li key={`a${index}`}>{assumption}</li>
                    ))}
                  </ul>
                </details>
              )}
              <form
                className="revision-composer"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (revision.trim()) {
                    void revise({ message: revision });
                    setRevision("");
                  }
                }}
              >
                <div className="revision-icon">
                  <Sparkles size={19} />
                </div>
                <label className="sr-only" htmlFor="revision">
                  Adjust your trip
                </label>
                <input
                  id="revision"
                  value={revision}
                  onChange={(event) => setRevision(event.target.value)}
                  disabled={busy}
                  maxLength={2000}
                  placeholder="Make it yours. Try “a slower pace” or “a cheaper hotel”…"
                />
                <button
                  className="primary-button icon-only"
                  disabled={busy || !revision.trim()}
                  aria-label="Send trip revision"
                >
                  <Send size={18} />
                </button>
              </form>
            </>
          )}
          <footer className="workspace-footer">
            <Compass size={15} />
            <span>A thoughtful plan. Room for the unexpected.</span>
            <span>Built with Deep Agents</span>
          </footer>
        </main>
      </div>
      {quote && (
        <BookingDialog
          quote={quote}
          busy={bookingBusy}
          error={bookingError}
          onDecision={(decision) => void decide(decision)}
        />
      )}
    </div>
  );
}

function Progress({
  events,
  busy,
}: {
  events: ProgressEvent[];
  busy: boolean;
}) {
  const visible = events.filter((event) => event.type !== "plan");
  return (
    <details className="progress-panel" open={busy || undefined}>
      <summary>
        {busy ? (
          <LoaderCircle className="spin" size={17} />
        ) : (
          <CheckCircle2 size={17} />
        )}
        <strong>
          {busy ? "Putting your trip together" : "Your planning trace"}
        </strong>
        <span>{visible.length} updates</span>
        <ChevronDown size={16} />
      </summary>
      <ol aria-live="polite">
        {visible.map((event, index) => (
          <li key={`${index}-${event.at}`} className={event.type}>
            {event.type === "recovery" ? (
              <AlertTriangle size={15} />
            ) : (
              <Check size={15} />
            )}
            <div>
              <span className="event-type">{event.type}</span>
              <p>{event.message}</p>
            </div>
          </li>
        ))}
        {busy && (
          <li>
            <LoaderCircle className="spin" size={15} />
            <p>Working on the next step…</p>
          </li>
        )}
      </ol>
    </details>
  );
}

function EmptyState({ busy }: { busy: boolean }) {
  return (
    <section className="empty-state">
      <div className="empty-map-art" aria-hidden="true">
        <div className="map-art-road one" />
        <div className="map-art-road two" />
        <div className="map-art-park" />
        <div className="map-art-block" />
        <div className="map-art-water" />
        <div className="map-art-pin">
          <MapPin size={29} />
        </div>
        <span className="map-art-dot a" />
        <span className="map-art-dot b" />
        <Compass className="map-art-compass" size={28} />
      </div>
      <span className="eyebrow">A PLACE FOR YOUR NEXT ADVENTURE</span>
      <h3>
        {busy
          ? "A thoughtful trip is taking shape."
          : "The world is full of good detours."}
      </h3>
      <p>
        {busy
          ? "Follow the planning trace above as your assistant researches stays, places, and routes."
          : "Choose your dates and the things you love. Your itinerary, map, and hotel shortlist will come together here."}
      </p>
      <div className="empty-features">
        <span>
          <MapPin size={17} />A route that makes sense
        </span>
        <span>
          <Landmark size={17} />
          Places worth your time
        </span>
        <span>
          <Hotel size={17} />A stay that fits
        </span>
      </div>
    </section>
  );
}

function BudgetSummary({ plan }: { plan: TripPlan }) {
  const budget = plan.budget;
  const parts = [
    { label: "Your stay", value: budget.hotel_total, className: "stay" },
    {
      label: "Experiences",
      value: budget.activities_total,
      className: "experiences",
    },
    {
      label: "Getting around",
      value: budget.transport_total,
      className: "transport",
    },
  ];
  return (
    <section className="budget-card" aria-label="Trip budget">
      <div className="budget-main">
        <span className="eyebrow">ESTIMATED LISTED COSTS</span>
        <strong>{money(budget.estimated_total, budget.currency)}</strong>
        <span>of {money(budget.total_limit, budget.currency)} budget</span>
      </div>
      <div className="budget-breakdown">
        <div className="budget-track">
          {parts.map((part) => (
            <span
              key={part.label}
              className={part.className}
              style={{
                width: `${Math.min(100, Math.max(0, (part.value / Math.max(budget.total_limit, budget.estimated_total, 1)) * 100))}%`,
              }}
            />
          ))}
        </div>
        <div className="budget-parts">
          {parts.map((part) => (
            <div key={part.label}>
              <span>
                <i className={part.className} />
                {part.label}
              </span>
              <strong>{plan.mode === "live" && part.value === 0 && part.className !== "stay" ? "Not priced" : money(part.value, budget.currency)}</strong>
            </div>
          ))}
        </div>
      </div>
      <div
        className={`budget-remaining ${budget.remaining < 0 ? "over-budget" : ""}`}
      >
        {budget.remaining >= 0 ? (
          <CheckCircle2 size={17} />
        ) : (
          <AlertTriangle size={17} />
        )}
        <strong>{money(Math.abs(budget.remaining), budget.currency)}</strong>
        <span>
          {budget.remaining >= 0 ? "room in your budget" : "over your budget"}
        </span>
      </div>
      <p className="budget-exclusions">Meals and unpriced admission or transport are excluded. This is a partial estimate.</p>
    </section>
  );
}

function DayTimeline({
  day,
  plan,
  selectedId,
  onSelect,
  onRemove,
  disabled,
}: {
  day: DayPlan;
  plan: TripPlan;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onRemove: (id: string) => void;
  disabled: boolean;
}) {
  return (
    <div className="day-timeline">
      <div className="day-intro">
        <span>
          {dateLabel(day.date, {
            weekday: "long",
            month: "short",
            day: "numeric",
          })}
        </span>
        <span>
          {day.activities.length} stops ·{" "}
          {plan.mode === "live" && day.estimated_cost === 0 ? "Prices not provided" : money(day.estimated_cost, plan.budget.currency)}
        </span>
      </div>
      {day.activities.length === 0 && (
        <p className="no-results">
          A little open space. Add a place from Discover more.
        </p>
      )}
      {day.activities.map((activity, index) => {
        const place = plan.places.find((item) => item.id === activity.place_id);
        const route = day.routes.find((item) => item.to_place_id === activity.place_id);
        return (
          <div className="timeline-group" key={activity.id}>
            {route && (
              <div className="travel-leg">
                <span />
                {route.estimated ? "~" : ""}
                {route.duration_minutes} min{" "}
                {route.mode === "walk"
                  ? "walk"
                  : route.mode === "transit"
                    ? "by transit"
                    : "drive"}
                <small>{route.distance_km.toFixed(1)} km</small>
              </div>
            )}
            <article
              className={`timeline-item ${selectedId === activity.place_id ? "selected" : ""}`}
            >
              <div className="timeline-number">{index + 1}</div>
              <div className="timeline-body">
                <div className="activity-meta">
                  <span>
                    {activity.start_time} – {activity.end_time}
                  </span>
                  <span>{place?.category ?? activity.kind}</span>
                </div>
                <button
                  className="place-title-button"
                  onClick={() => onSelect(activity.place_id)}
                >
                  {activity.title}
                </button>
                <p>{activity.description || place?.description}</p>
                <div className="activity-bottom">
                  <span>
                    <Clock3 size={13} />
                    {place?.visit_minutes ??
                      Math.max(
                        0,
                        timeMinutes(activity.end_time) -
                          timeMinutes(activity.start_time),
                      )}{" "}
                    min
                  </span>
                  <span>
                    {activity.cost
                      ? money(activity.cost, plan.budget.currency)
                      : plan.mode === "live" ? "Price not provided" : "No planned entry cost"}
                  </span>
                  {place && (
                    <a href={place.source.url} target="_blank" rel="noreferrer">
                      Source
                      <ExternalLink size={12} />
                    </a>
                  )}
                </div>
              </div>
              <button
                className="remove-stop"
                title={`Remove ${activity.title}`}
                aria-label={`Remove ${activity.title}`}
                disabled={disabled}
                onClick={() => onRemove(activity.place_id)}
              >
                <X size={14} />
              </button>
            </article>
          </div>
        );
      })}
    </div>
  );
}

function timeMinutes(value: string) {
  const [hours, minutes] = value.split(":").map(Number);
  return hours * 60 + minutes;
}

function HotelCard({
  hotel,
  rooms,
  selected,
  busy,
  onSelect,
  onBook,
  onLocate,
}: {
  hotel: HotelOffer;
  rooms: number;
  selected: boolean;
  busy: boolean;
  onSelect: () => void;
  onBook: () => void;
  onLocate: () => void;
}) {
  const expired = new Date(hotel.expires_at).getTime() <= Date.now();
  return (
    <article className={`hotel-card panel ${selected ? "selected-hotel" : ""}`}>
      <div className="hotel-card-top">
        <span className="hotel-illustration">
          <Hotel size={30} strokeWidth={1.4} />
        </span>
        <div className="hotel-card-badges">
          {selected && (
            <span className="selected-label">
              <Check size={12} />
              Your home base
            </span>
          )}
          {hotel.rating !== null && (
            <span className="rating-label">
              {hotel.rating.toFixed(1)}
              <span>/ 5</span>
            </span>
          )}
        </div>
      </div>
      <div className="hotel-card-body">
        <h4>{hotel.name}</h4>
        <button className="location-button" onClick={onLocate}>
          <MapPin size={14} />
          Show on map
        </button>
        <p className="room-name">{hotel.room_name}</p>
        <div className="amenities">
          {hotel.amenities.slice(0, 4).map((amenity) => (
            <span key={amenity}>{amenity}</span>
          ))}
        </div>
        <p className="cancellation-policy">
          <ShieldCheck size={14} />
          {hotel.cancellation_policy}
        </p>
        <div className="hotel-price">
          <div>
            <strong>{money(hotel.total_price, hotel.currency)}</strong>
            <span>total · {hotel.nights} nights · {rooms} room{rooms > 1 ? "s" : ""}</span>
          </div>
          <span>{money(hotel.nightly_price, hotel.currency)} / night, all rooms</span>
        </div>
        <div className="hotel-actions">
          <button
            className="secondary-button"
            disabled={busy || selected || !hotel.available || expired}
            onClick={onSelect}
          >
            {selected ? "Selected stay" : "Use this stay"}
          </button>
          <button
            className="primary-button"
            disabled={busy || !hotel.available || expired}
            onClick={onBook}
          >
            Ask agent to book
          </button>
        </div>
        {expired && (
          <p className="input-hint">
            This offer expired. Create a new plan to refresh it.
          </p>
        )}
        <div className="source-row">
          <a href={hotel.source.url} target="_blank" rel="noreferrer">
            {hotel.source.label}
            <ExternalLink size={12} />
          </a>
          {isSafeUrl(hotel.booking_url) && (
            <a href={hotel.booking_url} target="_blank" rel="noreferrer">
              Book on provider
              <ExternalLink size={12} />
            </a>
          )}
        </div>
      </div>
    </article>
  );
}

function PlaceCard({
  place,
  live,
  scheduled,
  busy,
  onToggle,
  onLocate,
}: {
  place: Place;
  live: boolean;
  scheduled: boolean;
  busy: boolean;
  onToggle: () => void;
  onLocate: () => void;
}) {
  return (
    <article className="place-card panel">
      <div
        className={`place-symbol ${place.category.toLowerCase().includes("food") ? "food" : ""}`}
      >
        <Landmark size={25} strokeWidth={1.5} />
      </div>
      <div className="place-category">
        {place.category}
        {place.rating !== null && <span>{place.rating.toFixed(1)} / 5</span>}
      </div>
      <h4>{place.name}</h4>
      <p>{place.description}</p>
      <div className="place-facts">
        <span>
          <Clock3 size={14} />
          {place.visit_minutes} min
        </span>
        <span>
          {place.estimated_cost
            ? money(place.estimated_cost, place.currency)
            : live ? "Price not provided" : "No planned entry cost"}
        </span>
      </div>
      {place.opening_hours && (
        <p className="opening-hours">{place.opening_hours}</p>
      )}
      <div className="place-card-actions">
        <button className="secondary-button" disabled={busy} onClick={onToggle}>
          {scheduled ? <Check size={14} /> : <Plus size={14} />}
          {scheduled ? "Remove from trip" : "Add to trip"}
        </button>
        <button
          className="icon-button"
          onClick={onLocate}
          aria-label={`Show ${place.name} on map`}
          title="Show on map"
        >
          <MapPin size={17} />
        </button>
      </div>
      <a
        className="place-source"
        href={place.source.url}
        target="_blank"
        rel="noreferrer"
      >
        {place.source.label}
        <ExternalLink size={12} />
      </a>
    </article>
  );
}

function BookingDialog({
  quote,
  busy,
  error,
  onDecision,
}: {
  quote: BookingQuote;
  busy: boolean;
  error: string;
  onDecision: (decision: "approve" | "reject") => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    dialogRef.current?.showModal();
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const expired = new Date(quote.expires_at).getTime() <= now;
  return (
    <dialog
      ref={dialogRef}
      className="booking-dialog"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onDecision("reject");
      }}
      aria-labelledby="booking-title"
    >
      <div className="dialog-header">
        <span className="simulation-label">
          <ShieldCheck size={15} />
          SIMULATED BOOKING
        </span>
        <button
          className="icon-button"
          aria-label="Reject and close booking"
          disabled={busy}
          onClick={() => onDecision("reject")}
        >
          <X size={20} />
        </button>
      </div>
      <h2 id="booking-title">
        A good stay.
        <br />
        Your final say.
      </h2>
      <p className="dialog-intro">
        Review the exact offer before your agent calls the dummy booking API. No
        real reservation or payment will be made.
      </p>
      <div className="quote-hotel">
        <Hotel size={26} />
        <div>
          <strong>{quote.hotel_name}</strong>
          <span>{quote.room_name}</span>
        </div>
      </div>
      <dl className="quote-details">
        <div>
          <dt>Check in</dt>
          <dd>
            {dateLabel(quote.check_in, {
              month: "short",
              day: "numeric",
              year: "numeric",
            })}
          </dd>
        </div>
        <div>
          <dt>Check out</dt>
          <dd>
            {dateLabel(quote.check_out, {
              month: "short",
              day: "numeric",
              year: "numeric",
            })}
          </dd>
        </div>
        <div>
          <dt>Travellers</dt>
          <dd>{quote.adults} adults</dd>
        </div>
        <div>
          <dt>Rooms</dt>
          <dd>{quote.rooms}</dd>
        </div>
      </dl>
      <div className="quote-policy">
        <ShieldCheck size={16} />
        <p>{quote.cancellation_policy}</p>
      </div>
      <div className="quote-total">
        <span>Total for this offer</span>
        <strong>{money(quote.total_price, quote.currency)}</strong>
      </div>
      <p className={`quote-expiry ${expired ? "expired" : ""}`}>
        {expired
          ? "This quote has expired. Close it and request a new quote."
          : `Quote expires at ${new Date(quote.expires_at).toLocaleTimeString("en", { hour: "2-digit", minute: "2-digit" })}. Changes require new approval.`}
      </p>
      {error && (
        <p className="dialog-error" role="alert">
          {error}
        </p>
      )}
      <div className="dialog-actions">
        <button
          className="secondary-button"
          disabled={busy}
          onClick={() => onDecision("reject")}
        >
          Reject
        </button>
        <button
          className="primary-button"
          disabled={busy || expired || quote.status !== "awaiting_approval"}
          onClick={() => onDecision("approve")}
        >
          {busy ? (
            <LoaderCircle size={16} className="spin" />
          ) : (
            <Check size={16} />
          )}
          Approve simulated booking
        </button>
      </div>
    </dialog>
  );
}
