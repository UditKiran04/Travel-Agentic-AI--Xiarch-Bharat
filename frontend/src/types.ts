export type Location = { lat: number; lng: number };
export type Source = { label: string; url: string; retrieved_at: string };
export type TripRequest = {
  destination: string;
  start_date: string;
  end_date: string;
  adults: number;
  rooms: number;
  budget_total: number;
  currency: string;
  interests: string[];
  pace: "relaxed" | "balanced" | "packed";
  transport: "walk" | "drive" | "transit";
  message: string;
  mode: "demo" | "live";
  booker_country: string;
  simulate_failure:
    "hotel_timeout" | "maps_timeout" | "invalid_response" | null;
  selected_hotel_id?: string | null;
  excluded_place_ids?: string[];
  included_place_ids?: string[];
};
export type Place = {
  id: string;
  name: string;
  location: Location;
  category: string;
  description: string;
  rating: number | null;
  visit_minutes: number;
  estimated_cost: number;
  currency: string;
  opening_hours: string | null;
  source: Source;
};
export type HotelOffer = {
  id: string;
  hotel_id: string;
  name: string;
  location: Location;
  nightly_price: number;
  total_price: number;
  currency: string;
  nights: number;
  rating: number | null;
  amenities: string[];
  cancellation_policy: string;
  room_name: string;
  booking_url: string | null;
  source: Source;
  available: boolean;
  expires_at: string;
};
export type RouteLeg = {
  from_place_id: string;
  to_place_id: string;
  mode: "walk" | "drive" | "transit";
  duration_minutes: number;
  distance_km: number;
  polyline: Location[];
  estimated: boolean;
  source: Source;
};
export type Activity = {
  id: string;
  place_id: string;
  title: string;
  start_time: string;
  end_time: string;
  description: string;
  cost: number;
  kind: "visit" | "meal" | "free_time";
};
export type DayPlan = {
  day_number: number;
  date: string;
  activities: Activity[];
  routes: RouteLeg[];
  estimated_cost: number;
};
export type Budget = {
  total_limit: number;
  hotel_total: number;
  activities_total: number;
  transport_total: number;
  estimated_total: number;
  currency: string;
  remaining: number;
};
export type TripPlan = {
  id: string;
  request: TripRequest;
  destination: string;
  summary: string;
  days: DayPlan[];
  places: Place[];
  hotels: HotelOffer[];
  selected_hotel_id: string | null;
  budget: Budget;
  warnings: string[];
  assumptions: string[];
  mode: "demo" | "live";
  created_at: string;
};
export type ProgressEvent = {
  type: "planning" | "tool" | "recovery" | "validation" | "plan" | "error";
  message: string;
  data: Record<string, unknown>;
  at: string;
};
export type AppConfig = {
  demo_available: boolean;
  live_available: boolean;
  live_reason: string;
  google_maps_browser_key: string;
};
export type RevisionRequest = {
  message?: string;
  hotel_offer_id?: string;
  excluded_place_ids?: string[];
  included_place_ids?: string[];
};
export type BookingQuote = {
  id: string;
  trip_id: string;
  offer_id: string;
  hotel_name: string;
  room_name: string;
  check_in: string;
  check_out: string;
  adults: number;
  rooms: number;
  total_price: number;
  currency: string;
  cancellation_policy: string;
  expires_at: string;
  simulation: true;
  status: "awaiting_approval" | "confirmed" | "rejected" | "expired";
};
export type BookingConfirmation = {
  id: string;
  quote_id: string;
  reference: string;
  status: "confirmed";
  simulation: true;
  message: string;
};
