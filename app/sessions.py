"""Persistent single-printer customer sessions. No billing or HTTP side effects."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import sqlite3
from uuid import uuid4

from app.printer.snmp import CounterSnapshot, PrinterError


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
    return CounterSnapshot(**json.loads(value))


def now():
    return datetime.now(timezone.utc).isoformat()


class SessionEngine:
    """SQLite state machine. source_id must identify the counter stream.

    For real hardware use a stable device identity; for an in-memory mock use
    a unique process/instance identity so a reset cannot silently resume billing.
    """

    def __init__(self, path, printer, source_id):
        if not source_id:
            raise ValueError("A counter source identity is required")
        self.path = str(path)
        self.printer = printer
        self.source_id = source_id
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
        for key in ("start_snapshot", "last_snapshot", "end_snapshot", "quantities"):
            if result[key] is not None:
                result[key] = json.loads(result[key])
        return result

    def current(self):
        with self._transaction() as db:
            return self._view(self._open(db))

    def start(self):
        with self._transaction() as db:
            if self._open(db) is not None:
                raise SessionConflict("An unfinished session already exists")
            snapshot = self.printer.read()
            session_id = str(uuid4())
            db.execute("""
                INSERT INTO sessions
                (id,source_id,state,started_at,updated_at,start_snapshot,last_snapshot,quantities)
                VALUES (?,?,'active',?,?,?,?,?)
            """, (session_id, self.source_id, snapshot.timestamp, now(),
                  encode(snapshot), encode(snapshot), json.dumps(asdict(Quantities(0,0,0,0)))))
            return self._view(self._open(db))

    def _active(self, db, session_id):
        row = self._open(db)
        if row is None or row["id"] != session_id or row["state"] != "active":
            raise SessionConflict("No matching active session")
        if row["source_id"] != self.source_id:
            raise SessionConflict("Counter source changed; cancel or investigate session")
        return row

    def _capture(self, session_id, finish):
        with self._transaction() as db:
            row = self._active(db, session_id)
            end = self.printer.read()
            quantities_between(decode(row["last_snapshot"]), end)
            quantities = quantities_between(decode(row["start_snapshot"]), end)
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
