"""Persistent single-printer customer sessions. No billing or HTTP side effects."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import json
import sqlite3
import time
from uuid import uuid4

from app.printer.snmp import CounterSnapshot, PrinterError
from app.printer.sheets import BillingSnapshot, SheetGroup, sheet_summary, difference
from app.shop import SERVICE_DEFAULTS, validate_catalog, service_lines, customer_data, clean_text
from app.pricing import quote, DEFAULT_RATES, validate_rates, validate_tiers, PricingError, KEYS, DEFAULT_TIERS


class SessionConflict(RuntimeError):
    """Requested transition is not valid for the current session."""


@dataclass(frozen=True)
class Quantities:
    a4_bw: int
    a4_color: int
    a3_bw: int
    a3_color: int

    @property
    def total(self):
        return sum(asdict(self).values())


def quantities_between(start: CounterSnapshot, end: CounterSnapshot) -> Quantities:
    delta = {
        key: value - getattr(start, key)
        for key, value in asdict(end).items() if key != "timestamp"
    }
    if any(n < 0 for n in delta.values()):
        raise PrinterError("Printer counter decreased; session requires manual review")
    quantities = Quantities(
        a4_bw=delta["bw"] - delta["large_bw"],
        a4_color=delta["color"] - delta["large_color"],
        a3_bw=delta["large_bw"],
        a3_color=delta["large_color"],
    )
    if any(n < 0 for n in asdict(quantities).values()) or quantities.total != delta["total"]:
        raise PrinterError("Inconsistent impression differences")
    return quantities


def encode(snapshot):
    return json.dumps(asdict(snapshot), sort_keys=True)


def decode(value):
    data = json.loads(value)
    if "impressions" not in data:
        return CounterSnapshot(**data)
    return BillingSnapshot(
        impressions=CounterSnapshot(**data["impressions"]),
        sheets=data["sheets"], duplex=data["duplex"],
        printing=SheetGroup(**data["printing"]),
        copying=SheetGroup(**data["copying"]),
    )


def impressions(snapshot):
    return snapshot.impressions if isinstance(snapshot, BillingSnapshot) else snapshot


def session_delta(start, end):
    if type(start) is not type(end):
        raise SessionConflict("Counter snapshot format changed; cancel or investigate session")
    if isinstance(start, BillingSnapshot):
        sheet_summary(start, end)
    return quantities_between(impressions(start), impressions(end))


def check_progress(start, end):
    """Between polls, counters may be out of phase. Only enforce monotonicity."""
    if type(start) is not type(end):
        raise SessionConflict("Counter snapshot format changed; investigate session")
    difference(impressions(start), impressions(end))
    if isinstance(start, BillingSnapshot):
        if end.sheets < start.sheets or end.duplex < start.duplex:
            raise PrinterError("Counter decreased; manual review required")
        for group in ("printing", "copying"):
            difference(getattr(start, group), getattr(end, group))


def now():
    return datetime.now(timezone.utc).isoformat()


class SessionEngine:
    """SQLite state machine. source_id must identify the counter stream.

    For real hardware use a stable device identity; for an in-memory mock use
    a unique process/instance identity so a reset cannot silently resume billing.
    """

    def __init__(self, path, printer, source_id, *, sheet_aware=False):
        if not source_id:
            raise ValueError("A counter source identity is required")
        self.path = str(path)
        self.printer = printer
        self.source_id = source_id
        self.live = source_id.startswith("live:")
        self.source_pattern = "live:%" if self.live else "mock:%"
        self.sheet_aware = sheet_aware
        with self._transaction() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN
                        ('active','review','completed','cancelled')),
                    started_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    start_snapshot TEXT NOT NULL,
                    last_snapshot TEXT NOT NULL,
                    end_snapshot TEXT,
                    quantities TEXT
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS customers (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, discounts TEXT NOT NULL,
                    note TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS voids (
                    session_id TEXT PRIMARY KEY REFERENCES sessions(id),
                    reason TEXT NOT NULL, created_at TEXT NOT NULL
                )
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(sessions)")}
            if "kind" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN kind TEXT NOT NULL DEFAULT 'print'")
            if "checkout" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN checkout TEXT")
            db.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS one_open_session
                ON sessions ((1)) WHERE state IN ('active','review')
            """)

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _open(db):
        return db.execute(
            "SELECT * FROM sessions WHERE state IN ('active','review')"
        ).fetchone()

    @staticmethod
    def _view(row):
        if row is None:
            return None
        result = dict(row)
        for key in ("start_snapshot", "last_snapshot", "end_snapshot", "quantities", "checkout"):
            if result[key] is not None:
                result[key] = json.loads(result[key])
        if result["kind"] == "service":
            result["sheet_summary"] = {"sheets": 0, "duplex": 0,
                "impression_delta": {"total": 0, "bw": 0, "color": 0},
                "groups": {}, "warnings": [], "requires_review": False}
        elif "impressions" in result["start_snapshot"]:
            result["sheet_summary"] = sheet_summary(
                decode(row["start_snapshot"]), decode(row["last_snapshot"])
            )
        return result

    def _read(self):
        return self.printer.read_billing() if self.sheet_aware else self.printer.read()

    def current(self):
        with self._transaction() as db:
            return self._view(self._open(db))

    def start(self):
        with self._transaction() as db:
            if self._open(db) is not None:
                raise SessionConflict("An unfinished session already exists")
            snapshot = self._read()
            if self.live:
                time.sleep(2)
                second = self._read()
                session_delta(snapshot, second)
                first_data, second_data = asdict(snapshot), asdict(second)
                for data in (first_data, second_data):
                    data.get("impressions", data).pop("timestamp")
                if first_data != second_data:
                    raise SessionConflict("Counters still changing; wait for printer idle")
                snapshot = second
            session_id = str(uuid4())
            db.execute("""
                INSERT INTO sessions
                (id,source_id,state,started_at,updated_at,start_snapshot,last_snapshot,quantities)
                VALUES (?,?,'active',?,?,?,?,?)
            """, (session_id, self.source_id, impressions(snapshot).timestamp, now(),
                  encode(snapshot), encode(snapshot), json.dumps(asdict(Quantities(0,0,0,0)))))
            return self._view(self._open(db))

    def start_service(self):
        """A service-only transaction does not read or fabricate printer measurements."""
        with self._transaction() as db:
            if self._open(db) is not None:
                raise SessionConflict("An unfinished session already exists")
            stamp = now()
            db.execute("""
                INSERT INTO sessions
                (id,source_id,state,started_at,updated_at,start_snapshot,last_snapshot,quantities,kind)
                VALUES (?,?,'review',?,?,'{}','{}',?,'service')
            """, (str(uuid4()), self.source_id, stamp, stamp,
                  json.dumps(asdict(Quantities(0,0,0,0)))))
            return self._view(self._open(db))

    def _active(self, db, session_id):
        row = self._open(db)
        if row is None or row["id"] != session_id or row["state"] != "active":
            raise SessionConflict("No matching active session")
        if row["source_id"] != self.source_id:
            raise SessionConflict("Counter source changed; cancel or investigate session")
        return row

    def _capture(self, session_id, finish, settle_seconds=None):
        with self._transaction() as db:
            row = self._active(db, session_id)
            end = self._read()
            check_progress(decode(row["last_snapshot"]), end)
            start = decode(row["start_snapshot"])
            quantities = session_delta(start, end)
            if self.live and not finish and isinstance(start, BillingSnapshot):
                summary = sheet_summary(start, end)
                if any("size/duplex allocation ambiguous" not in w for w in summary["warnings"]):
                    raise PrinterError("Printer counters are temporarily inconsistent; retaining last reading")
            if settle_seconds is not None:
                time.sleep(settle_seconds)
                second = self._read()
                check_progress(end, second)
                first_data, second_data = asdict(end), asdict(second)
                for data in (first_data, second_data):
                    data.get("impressions", data).pop("timestamp")
                if first_data != second_data:
                    raise SessionConflict("Counters still changing; finish again when printing stops")
                end = second
            db.execute("""
                UPDATE sessions SET state=?, updated_at=?, last_snapshot=?,
                    end_snapshot=?, quantities=? WHERE id=?
            """, ("review" if finish else "active", now(), encode(end),
                  encode(end) if finish else None, json.dumps(asdict(quantities)), session_id))
            return self._view(self._open(db))

    def observe(self, session_id):
        return self._capture(session_id, finish=False)

    def stop(self, session_id):
        """Freeze the current snapshot. Caller must ensure printing has finished."""
        return self._capture(session_id, finish=True)

    def stop_stable(self, session_id, *, settle_seconds=2):
        """Freeze only after two matching reads; not a hardware idle guarantee."""
        if not 0 <= settle_seconds <= 10:
            raise ValueError("Invalid settling interval")
        return self._capture(session_id, finish=True, settle_seconds=settle_seconds)

    def _review(self, db, session_id):
        row = self._open(db)
        if row is None or row["id"] != session_id or row["state"] != "review":
            raise SessionConflict("No matching review session")
        if row["source_id"].startswith("live:") != self.live:
            raise SessionConflict("Session belongs to a different billing mode; cancel or switch mode")
        return row

    @staticmethod
    def _rates(db):
        row = db.execute("SELECT value FROM settings WHERE key='rates'").fetchone()
        return {**DEFAULT_RATES, **(validate_rates(json.loads(row["value"])) if row else {})}

    def rates(self):
        with self._transaction() as db:
            return self._rates(db)

    def set_rates(self, rates):
        patch = validate_rates(rates)
        with self._transaction() as db:
            merged = {**self._rates(db), **patch}
            db.execute("INSERT INTO settings (key,value) VALUES ('rates',?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (json.dumps(merged, sort_keys=True),))
            return merged

    @staticmethod
    def _tiers(db):
        row = db.execute("SELECT value FROM settings WHERE key='unit_discount_tiers'").fetchone()
        return validate_tiers(json.loads(row["value"])) if row else validate_tiers(DEFAULT_TIERS)

    def tiers(self):
        with self._transaction() as db:
            return self._tiers(db)

    def set_tiers(self, tiers):
        tiers = validate_tiers(tiers)
        with self._transaction() as db:
            db.execute("INSERT INTO settings (key,value) VALUES ('unit_discount_tiers',?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (json.dumps(tiers),))
            return tiers

    def estimate(self, session_id, *, student=False):
        with self._transaction() as db:
            row = self._view(self._active(db, session_id))
            try:
                result = self._checkout_quote(db, row, {"student": student})
            except PricingError as exc:
                return {"quote": None, "reason": str(exc)}
            return {"quote": result, "reason": None}

    @staticmethod
    def _catalog(db):
        row = db.execute("SELECT value FROM settings WHERE key='service_rates'").fetchone()
        rates = validate_catalog(json.loads(row["value"])) if row else {}
        return {key: {**value, "rate": rates.get(key, value["rate"])}
                for key, value in SERVICE_DEFAULTS.items()}

    def catalog(self):
        with self._transaction() as db:
            return self._catalog(db)

    def set_catalog(self, rates):
        patch = validate_catalog(rates)
        with self._transaction() as db:
            merged = {k: v["rate"] for k, v in self._catalog(db).items()}
            merged.update(patch)
            db.execute("INSERT INTO settings (key,value) VALUES ('service_rates',?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (json.dumps(merged),))
            return self._catalog(db)

    @staticmethod
    def _customer(row):
        return {**dict(row), "discounts": json.loads(row["discounts"])} if row else None

    def customers(self):
        with self._transaction() as db:
            return [self._customer(row) for row in db.execute(
                "SELECT * FROM customers WHERE archived=0 ORDER BY name COLLATE NOCASE,id")]

    def save_customer(self, name, discounts=None, note="", customer_id=None):
        data = customer_data(name, discounts, note)
        with self._transaction() as db:
            if customer_id is None:
                customer_id = str(uuid4())
                db.execute("INSERT INTO customers (id,name,discounts,note) VALUES (?,?,?,?)",
                           (customer_id,data["name"],json.dumps(data["discounts"]),data["note"]))
            else:
                result = db.execute("UPDATE customers SET name=?,discounts=?,note=? WHERE id=? AND archived=0",
                                    (data["name"],json.dumps(data["discounts"]),data["note"],customer_id))
                if not result.rowcount:
                    raise SessionConflict("Customer not found")
            return self._customer(db.execute("SELECT * FROM customers WHERE id=?",(customer_id,)).fetchone())

    def archive_customer(self, customer_id):
        with self._transaction() as db:
            if not db.execute("UPDATE customers SET archived=1 WHERE id=? AND archived=0",
                              (customer_id,)).rowcount:
                raise SessionConflict("Customer not found")
            return {"id": customer_id, "archived": True}

    def void_checkout(self, session_id, reason):
        reason = clean_text(reason, 500)
        with self._transaction() as db:
            row = db.execute("SELECT id FROM sessions WHERE id=? AND state='completed' "
                             "AND source_id LIKE ? AND checkout IS NOT NULL", (session_id,self.source_pattern)).fetchone()
            if row is None:
                raise SessionConflict("Completed transaction not found")
            if db.execute("SELECT 1 FROM voids WHERE session_id=?", (session_id,)).fetchone():
                raise SessionConflict("Transaction already voided")
            stamp = now()
            db.execute("INSERT INTO voids VALUES (?,?,?)", (session_id,reason,stamp))
            return {"session_id": session_id, "reason": reason, "created_at": stamp}

    def statistics(self, day=None):
        """Completed sessions in the current mode; paper is raw measured use."""
        params = [self.source_pattern]
        condition = ""
        if day is not None:
            start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=ZoneInfo("Europe/Budapest"))
            end = start + timedelta(days=1)
            condition = " AND updated_at>=? AND updated_at<?"
            params += [d.astimezone(timezone.utc).isoformat() for d in (start, end)]
        result = dict(transactions=0, revenue=0, discounts=0, billed_sheets=0,
                      physical_sheets=0, duplex_sheets=0, impressions=0,
                      a4_sheets=0, a3_sheets=0, unclassified_sheets=0,
                      missing_measurements=0, service_revenue=0, voided_transactions=0)
        with self._transaction() as db:
            rows = db.execute("SELECT * FROM sessions WHERE state='completed' "
                              "AND checkout IS NOT NULL AND source_id LIKE ?" + condition, params)
            for raw in rows:
                row = self._view(raw)
                c = row["checkout"]
                voided = db.execute("SELECT 1 FROM voids WHERE session_id=?", (row["id"],)).fetchone()
                if voided:
                    result["voided_transactions"] += 1
                else:
                    result["transactions"] += 1
                    result["revenue"] += c["total"]
                    result["discounts"] += c["discount_amount"]
                    result["billed_sheets"] += sum(c["quantities"].values())
                    result["service_revenue"] += c.get("service_subtotal", 0)
                if row["kind"] == "service":
                    continue
                s = row.get("sheet_summary")
                if not s:
                    result["missing_measurements"] += 1
                    continue
                result["physical_sheets"] += s["sheets"]
                result["duplex_sheets"] += s["duplex"]
                result["impressions"] += s["impression_delta"]["total"]
                # Size marginals are usable independently of duplex allocation,
                # but not if classified sheets fail to reconcile.
                groups = list(s["groups"].values())
                if (sum(g["sheets"] for g in groups) == s["sheets"]
                        and not any("classifications do not reconcile" in w for w in s["warnings"])):
                    large = sum(g["large"] for g in groups)
                    result["a3_sheets"] += large
                    result["a4_sheets"] += s["sheets"] - large
                else:
                    result["unclassified_sheets"] += s["sheets"]
        return {"day": day, "scope": "completed_live_sessions" if self.live else "completed_mock_sessions", **result}

    def completed(self, limit=30, offset=0):
        with self._transaction() as db:
            rows = db.execute(
                "SELECT id,source_id,updated_at,checkout,kind FROM sessions "
                "WHERE state='completed' AND checkout IS NOT NULL AND source_id LIKE ? "
                "ORDER BY updated_at DESC,id DESC LIMIT ? OFFSET ?", (self.source_pattern,limit,offset)
            ).fetchall()
            return [{**dict(row), "checkout": json.loads(row["checkout"]),
                     "void": self._void(db, row["id"])} for row in rows]

    @staticmethod
    def _void(db, session_id):
        row = db.execute("SELECT * FROM voids WHERE session_id=?", (session_id,)).fetchone()
        return dict(row) if row else None

    def completed_by_id(self, session_id):
        with self._transaction() as db:
            row = db.execute(
                "SELECT * FROM sessions WHERE id=? AND state='completed' "
                "AND checkout IS NOT NULL AND source_id LIKE ?", (session_id,self.source_pattern)
            ).fetchone()
            result = self._view(row)
            if result is not None and self._void(db, session_id):
                result["void"] = self._void(db, session_id)
            return result

    def _checkout_quote(self, db, row, options):
        options = dict(options)
        options.pop("classification_confirmed", None)  # compatibility with earlier clients
        customer_id = options.pop("customer_id", None)
        items = options.pop("items", None)
        customer = None
        if customer_id is not None:
            customer = self._customer(db.execute(
                "SELECT * FROM customers WHERE id=? AND archived=0", (customer_id,)).fetchone())
            if customer is None:
                raise PricingError("Customer not found")
            if options.get("custom_discounts") is None:
                options["custom_discounts"] = customer["discounts"]
        if row["kind"] == "service" and any((options.get("quantities") or {}).values()):
            raise PricingError("Service-only transaction cannot include print sheets")
        options["rates"] = {**self._rates(db), **validate_rates(options.get("rates") or {})}
        options["tiers"] = self._tiers(db)
        result = quote(row.get("sheet_summary"), **options)
        if self.live and row["kind"] == "print":
            groups = row.get("sheet_summary", {}).get("groups", {})
            unverified = (any(g["large"] for g in groups.values()) or
                          bool(groups.get("copying_color", {}).get("sheets", 0)) or
                          any(result["quantities"][k] for k in KEYS if k.startswith("a3_")))
            if row["state"] == "review":
                if unverified and not options.get("reason", "").strip():
                    raise PricingError("Unverified A3 or color copying requires a review reason")
            result["color_classification_policy"] = "printer_counters"
            result["unverified_category"] = unverified
        services = service_lines(items, self._catalog(db))
        if row["kind"] == "service" and not services:
            raise PricingError("Add at least one service item")
        extra = sum(item["total"] for item in services)
        result["print_subtotal"] = result["subtotal"]
        result["service_subtotal"] = extra
        result["items"] = services
        result["customer"] = {"id": customer["id"], "name": customer["name"]} if customer else None
        result["subtotal"] += extra
        result["total"] += extra
        return result

    def preview(self, session_id, **options):
        with self._transaction() as db:
            row = self._view(self._review(db, session_id))
            return self._checkout_quote(db, row, options)

    def complete(self, session_id, *, expected_total=None, **options):
        with self._transaction() as db:
            row = self._view(self._review(db, session_id))
            checkout = self._checkout_quote(db, row, options)
            if self.live and expected_total is None:
                raise SessionConflict("Expected total required for live checkout")
            if expected_total is not None and checkout["total"] != expected_total:
                raise SessionConflict("Price changed; recalculate before completing")
            db.execute(
                "UPDATE sessions SET state='completed',updated_at=?,checkout=? WHERE id=?",
                (now(), json.dumps(checkout, sort_keys=True), session_id),
            )
            return self._view(db.execute(
                "SELECT * FROM sessions WHERE id=?", (session_id,)
            ).fetchone())

    def cancel(self, session_id):
        """Explicitly abandon an open session without deleting its audit record."""
        with self._transaction() as db:
            row = self._open(db)
            if row is None or row["id"] != session_id:
                raise SessionConflict("No matching open session")
            db.execute(
                "UPDATE sessions SET state='cancelled',updated_at=? WHERE id=?",
                (now(), session_id),
            )
            return self._view(db.execute(
                "SELECT * FROM sessions WHERE id=?", (session_id,)
            ).fetchone())
