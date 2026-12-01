import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from app.models import BookingConfirmation, BookingQuote, TripPlan, utcnow


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS trips (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS quotes (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, payload TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, trip_fingerprint TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reservations (
                    quote_id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, payload TEXT NOT NULL
                );
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def save_trip(self, owner: str, plan: TripPlan):
        with self.connection() as db:
            existing = db.execute("SELECT owner FROM trips WHERE id=?", (plan.id,)).fetchone()
            if existing and existing["owner"] != owner:
                raise KeyError("Trip not found")
            db.execute("INSERT INTO trips VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                       (plan.id, owner, plan.model_dump_json()))

    def get_trip(self, owner: str, trip_id: str) -> TripPlan:
        with self.connection() as db:
            row = db.execute("SELECT payload FROM trips WHERE id=? AND owner=?", (trip_id, owner)).fetchone()
        if not row:
            raise KeyError("Trip not found")
        return TripPlan.model_validate_json(row["payload"])

    def save_quote(self, owner: str, quote: BookingQuote, fingerprint: str, trip_fingerprint: str):
        with self.connection() as db:
            db.execute("INSERT INTO quotes VALUES (?,?,?,?,?)", (quote.id, owner, quote.model_dump_json(),
                                                                fingerprint, trip_fingerprint))

    def get_quote(self, owner: str, quote_id: str):
        with self.connection() as db:
            row = db.execute("SELECT * FROM quotes WHERE id=? AND owner=?", (quote_id, owner)).fetchone()
        if not row:
            raise KeyError("Booking quote not found")
        return BookingQuote.model_validate_json(row["payload"]), row["fingerprint"], row["trip_fingerprint"]

    def update_quote(self, quote: BookingQuote):
        with self.connection() as db:
            db.execute("UPDATE quotes SET payload=? WHERE id=?", (quote.model_dump_json(), quote.id))

    def reject(self, owner: str, quote_id: str) -> BookingQuote:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM quotes WHERE id=? AND owner=?", (quote_id, owner)).fetchone()
            if not row:
                raise KeyError("Booking quote not found")
            quote = BookingQuote.model_validate_json(row["payload"])
            if quote.status == "confirmed":
                raise ValueError("This simulated reservation is already confirmed.")
            quote.status = "rejected"
            db.execute("UPDATE quotes SET payload=? WHERE id=?", (quote.model_dump_json(), quote.id))
        return quote

    def confirm(self, owner: str, quote_id: str, fingerprint: str, confirmation: BookingConfirmation):
        # Approval, idempotency, and rejection are checked under the same database write lock.
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM quotes WHERE id=? AND owner=?", (quote_id, owner)).fetchone()
            if not row:
                raise KeyError("Booking quote not found")
            quote = BookingQuote.model_validate_json(row["payload"])
            existing = db.execute("SELECT payload FROM reservations WHERE fingerprint=?", (fingerprint,)).fetchone()
            if existing:
                return BookingConfirmation.model_validate_json(existing["payload"])
            if quote.status != "awaiting_approval":
                raise ValueError("This quote is no longer awaiting approval.")
            if quote.expires_at <= utcnow():
                raise ValueError("This quote expired. Request a new quote.")
            trip = db.execute("SELECT payload FROM trips WHERE id=? AND owner=?", (quote.trip_id, owner)).fetchone()
            if not trip or digest(json.loads(trip["payload"])) != row["trip_fingerprint"]:
                raise ValueError("This trip changed. Request a new quote.")
            db.execute("INSERT INTO reservations VALUES (?,?,?)", (quote_id, fingerprint, confirmation.model_dump_json()))
            quote.status = "confirmed"
            db.execute("UPDATE quotes SET payload=? WHERE id=?", (quote.model_dump_json(), quote_id))
        return confirmation

    def confirmation(self, quote_id: str) -> BookingConfirmation | None:
        with self.connection() as db:
            row = db.execute("SELECT payload FROM reservations WHERE quote_id=?", (quote_id,)).fetchone()
        return BookingConfirmation.model_validate_json(row["payload"]) if row else None


def digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
