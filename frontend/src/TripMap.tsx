import { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import { AlertTriangle, Maximize2 } from "lucide-react";
import "leaflet/dist/leaflet.css";
import type { Location, TripPlan } from "./types";

type Point = {
  id: string;
  name: string;
  location: Location;
  hotel: boolean;
  number: number;
};
type Props = {
  plan: TripPlan;
  dayIndex: number;
  selectedId: string | null;
  onSelect: (id: string) => void;
  googleKey: string;
};
type GoogleMap = {
  fitBounds: (bounds: GoogleBounds, padding: number) => void;
  panTo: (location: Location) => void;
  setZoom: (zoom: number) => void;
};
type GoogleBounds = { extend: (location: Location) => void };
type GoogleMarker = {
  setMap: (map: GoogleMap | null) => void;
  addListener: (event: string, callback: () => void) => void;
};
type GooglePolyline = { setMap: (map: GoogleMap | null) => void };
type GoogleMaps = {
  Map: new (
    element: HTMLElement,
    options: Record<string, unknown>,
  ) => GoogleMap;
  Marker: new (options: Record<string, unknown>) => GoogleMarker;
  Polyline: new (options: Record<string, unknown>) => GooglePolyline;
  LatLngBounds: new () => GoogleBounds;
  SymbolPath: { CIRCLE: unknown };
};
let googlePromise: Promise<GoogleMaps> | null = null;

function loadGoogleMaps(key: string): Promise<GoogleMaps> {
  const browser = window as unknown as { google?: { maps: GoogleMaps } };
  if (browser.google?.maps) return Promise.resolve(browser.google.maps);
  if (googlePromise) return googlePromise;
  googlePromise = new Promise((resolve, reject) => {
    const script = document.createElement("script");
    const callbackName = "__roamGoogleMapsReady";
    const callbacks = window as unknown as Record<string, unknown>;
    const timer = window.setTimeout(() => {
      script.remove();
      delete callbacks[callbackName];
      googlePromise = null;
      reject(
        new Error(
          "Google Maps took too long to load. Your itinerary is still available.",
        ),
      );
    }, 20000);
    callbacks[callbackName] = () => {
      window.clearTimeout(timer);
      delete callbacks[callbackName];
      if (browser.google?.maps) resolve(browser.google.maps);
      else {
        googlePromise = null;
        reject(new Error("Google Maps could not be loaded."));
      }
    };
    script.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(key)}&callback=${callbackName}&loading=async`;
    script.async = true;
    script.onerror = () => {
      window.clearTimeout(timer);
      delete callbacks[callbackName];
      script.remove();
      googlePromise = null;
      reject(
        new Error(
          "Google Maps is unavailable. Check your browser key and network connection.",
        ),
      );
    };
    document.head.appendChild(script);
  });
  return googlePromise;
}

function mapPoints({
  plan,
  dayIndex,
  selectedId,
}: Pick<Props, "plan" | "dayIndex" | "selectedId">): Point[] {
  const points: Point[] = [];
  for (const [index, activity] of (
    plan.days[dayIndex]?.activities ?? []
  ).entries()) {
    const place = plan.places.find((item) => item.id === activity.place_id);
    if (place && !points.some((point) => point.id === place.id))
      points.push({
        id: place.id,
        name: place.name,
        location: place.location,
        hotel: false,
        number: index + 1,
      });
  }
  const hotel = plan.hotels.find(
    (item) =>
      item.id === plan.selected_hotel_id ||
      item.hotel_id === plan.selected_hotel_id,
  );
  if (hotel)
    points.push({
      id: hotel.id,
      name: hotel.name,
      location: hotel.location,
      hotel: true,
      number: 0,
    });
  if (selectedId && !points.some((point) => point.id === selectedId)) {
    const place = plan.places.find((item) => item.id === selectedId);
    const otherHotel = plan.hotels.find((item) => item.id === selectedId);
    if (place)
      points.push({
        id: place.id,
        name: place.name,
        location: place.location,
        hotel: false,
        number: points.filter((point) => !point.hotel).length + 1,
      });
    else if (otherHotel)
      points.push({
        id: otherHotel.id,
        name: otherHotel.name,
        location: otherHotel.location,
        hotel: true,
        number: 0,
      });
  }
  return points;
}

export default function TripMap(props: Props) {
  const { plan, dayIndex, selectedId, onSelect, googleKey } = props;
  const element = useRef<HTMLDivElement>(null);
  const leaflet = useRef<L.Map | null>(null);
  const leafletLayers = useRef<L.LayerGroup | null>(null);
  const googleMap = useRef<GoogleMap | null>(null);
  const googleMaps = useRef<GoogleMaps | null>(null);
  const googleOverlays = useRef<(GoogleMarker | GooglePolyline)[]>([]);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");
  const [tilesUnavailable, setTilesUnavailable] = useState(false);
  const points = useMemo(
    () => mapPoints({ plan, dayIndex, selectedId }),
    [plan, dayIndex, selectedId],
  );
  const pointsRef = useRef(points);
  pointsRef.current = points;

  useEffect(() => {
    setReady(false);
    setError("");
    setTilesUnavailable(false);
    let cancelled = false;
    if (!element.current) return;
    element.current.replaceChildren();
    if (plan.mode === "demo") {
      const map = L.map(element.current, {
        zoomControl: false,
        scrollWheelZoom: false,
      }).setView([26.9239, 75.8267], 12);
      leaflet.current = map;
      L.control.zoom({ position: "bottomright" }).addTo(map);
      const tiles = L.tileLayer(
        "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
        {
          attribution:
            '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
          maxZoom: 19,
        },
      ).addTo(map);
      tiles.on("tileerror", () => setTilesUnavailable(true));
      leafletLayers.current = L.layerGroup().addTo(map);
      const resize = new ResizeObserver(() => map.invalidateSize());
      resize.observe(element.current);
      setReady(true);
      return () => {
        resize.disconnect();
        map.remove();
        leaflet.current = null;
        leafletLayers.current = null;
      };
    }
    if (!googleKey) {
      setError(
        "A Google Maps browser key is needed to display this live plan. Open each place’s source link for its location.",
      );
      return;
    }
    void loadGoogleMaps(googleKey)
      .then((maps) => {
        if (cancelled || !element.current) return;
        googleMaps.current = maps;
        googleMap.current = new maps.Map(element.current, {
          center: pointsRef.current[0]?.location ?? {
            lat: 26.9239,
            lng: 75.8267,
          },
          zoom: 12,
          mapTypeControl: false,
          streetViewControl: false,
          fullscreenControl: false,
          clickableIcons: false,
        });
        setReady(true);
      })
      .catch((cause) => {
        if (!cancelled)
          setError(cause instanceof Error ? cause.message : "Map unavailable.");
      });
    return () => {
      cancelled = true;
      googleOverlays.current.forEach((overlay) => overlay.setMap(null));
      googleOverlays.current = [];
      googleMap.current = null;
      googleMaps.current = null;
    };
  }, [plan.mode, googleKey]);

  const fit = () => {
    if (!points.length) return;
    if (leaflet.current)
      leaflet.current.fitBounds(
        L.latLngBounds(
          points.map(
            (point) =>
              [point.location.lat, point.location.lng] as L.LatLngTuple,
          ),
        ),
        { padding: [42, 42], maxZoom: 14 },
      );
    if (googleMap.current && googleMaps.current) {
      const bounds = new googleMaps.current.LatLngBounds();
      points.forEach((point) => bounds.extend(point.location));
      googleMap.current.fitBounds(bounds, 42);
      if (points.length === 1) googleMap.current.setZoom(14);
    }
  };

  useEffect(() => {
    if (!ready) return;
    const routes = plan.days[dayIndex]?.routes ?? [];
    if (leaflet.current && leafletLayers.current) {
      const group = leafletLayers.current;
      group.clearLayers();
      routes.forEach((route) => {
        if (route.polyline.length >= 2)
          L.polyline(
            route.polyline.map(
              (location) => [location.lat, location.lng] as L.LatLngTuple,
            ),
            {
              color: "#497b77",
              weight: 3,
              opacity: 0.7,
              dashArray: route.estimated ? "6 8" : undefined,
            },
          ).addTo(group);
      });
      points.forEach((point) => {
        const icon = L.divIcon({
          className: "roam-map-marker-wrapper",
          html: `<span data-label="${point.hotel ? "H" : point.number}" class="roam-map-marker ${point.hotel ? "hotel-marker" : ""} ${selectedId === point.id ? "is-selected" : ""}"></span>`,
          iconSize: [34, 40],
          iconAnchor: [17, 36],
        });
        const label = document.createElement("span");
        label.textContent = point.name;
        L.marker([point.location.lat, point.location.lng], {
          icon,
          title: point.name,
          alt: point.name,
          keyboard: true,
        })
          .bindTooltip(label, { direction: "top", offset: [0, -30] })
          .on("click", () => onSelect(point.id))
          .addTo(group);
      });
    }
    if (googleMap.current && googleMaps.current) {
      const maps = googleMaps.current;
      const map = googleMap.current;
      googleOverlays.current.forEach((overlay) => overlay.setMap(null));
      googleOverlays.current = [];
      routes.forEach((route) => {
        if (route.polyline.length >= 2)
          googleOverlays.current.push(
            new maps.Polyline({
              path: route.polyline,
              geodesic: false,
              strokeColor: "#346e68",
              strokeOpacity: 0.75,
              strokeWeight: 4,
              map,
            }),
          );
      });
      points.forEach((point) => {
        const marker = new maps.Marker({
          map,
          position: point.location,
          title: point.name,
          label: {
            text: point.hotel ? "H" : String(point.number),
            color: "#ffffff",
            fontWeight: "700",
          },
          icon: {
            path: maps.SymbolPath.CIRCLE,
            scale: selectedId === point.id ? 18 : 15,
            fillColor: point.hotel ? "#bb7057" : "#24645d",
            fillOpacity: 1,
            strokeColor: "#ffffff",
            strokeWeight: 3,
          },
        });
        marker.addListener("click", () => onSelect(point.id));
        googleOverlays.current.push(marker);
      });
    }
    fit();
    const selected = points.find((point) => point.id === selectedId);
    if (selected) {
      leaflet.current?.panTo([selected.location.lat, selected.location.lng]);
      googleMap.current?.panTo(selected.location);
    }
  }, [ready, plan, dayIndex, points, selectedId, onSelect]);

  return (
    <div className="trip-map-container">
      <div
        className="trip-map"
        ref={element}
        role="region"
        aria-label={`Interactive map of ${plan.destination}, day ${dayIndex + 1}`}
      />
      {error ? (
        <div className="map-unavailable" role="status">
          <AlertTriangle size={24} />
          <p>{error}</p>
        </div>
      ) : (
        <>
          <button
            className="map-fit-button"
            onClick={fit}
            aria-label="Fit all stops on map"
            title="Fit all stops"
          >
            <Maximize2 size={17} />
          </button>
          {tilesUnavailable && (
            <div className="map-tile-notice" role="status">
              Map tiles are unavailable. Location markers still show your stops.
            </div>
          )}
        </>
      )}
      {selectedId && (
        <div className="selected-map-place">
          {points.find((point) => point.id === selectedId)?.name ??
            "Selected place"}
        </div>
      )}
    </div>
  );
}
