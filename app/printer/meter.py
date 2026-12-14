"""Persistent, independent physical printer meter; never creates customer sales."""
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo
import sqlite3

from app.sessions import encode, decode, now
from app.printer.snmp import PrinterError, SNMPPrinter
from app.printer.sheets import difference, sheet_summary

TZ = ZoneInfo("Europe/Budapest")
METRICS = ("sheets", "duplex", "impressions", "bw", "color", "a4_sheets",
           "a3_sheets", "unclassified_sheets")


def local_day(stamp):
    return datetime.fromisoformat(stamp).astimezone(TZ).date().isoformat()


def consumption(start, end):
    sides = difference(start.impressions, end.impressions)
    sheets, duplex = end.sheets - start.sheets, end.duplex - start.duplex
    # Do not silently interpret a reset as new output.
    for service in ("printing", "copying"):
        difference(getattr(start, service), getattr(end, service))
    if not 0 <= duplex <= sheets:
        raise PrinterError("Invalid physical sheet differences")
    if sides["total"] != sheets + duplex:
        raise PrinterError("Physical counters have not settled")
    large = None
    try:
        summary = sheet_summary(start, end)
        # Ambiguous duplex allocation does not affect size totals.
        if all("size/duplex allocation ambiguous" in w for w in summary["warnings"]):
            groups = summary["groups"].values()
            if sum(g["sheets"] for g in groups) == sheets:
                large = sum(g["large"] for g in groups)
    except PrinterError:
        pass
    return dict(sheets=sheets, duplex=duplex, impressions=sides["total"],
                bw=sides["bw"], color=sides["color"],
                a4_sheets=sheets-large if large is not None else 0,
                a3_sheets=large if large is not None else 0,
                unclassified_sheets=sheets if large is None else 0)


class PhysicalMeter:
    def __init__(self, path, source, interval=60):
        self.path, self.source, self.interval = str(path), source, interval
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS meter_state (
                source TEXT PRIMARY KEY, baseline TEXT, last_success TEXT,
                last_attempt TEXT, error TEXT, resets INTEGER NOT NULL DEFAULT 0, first_seen TEXT
            )""")
            if "first_seen" not in {r[1] for r in db.execute("PRAGMA table_info(meter_state)")}:
                db.execute("ALTER TABLE meter_state ADD COLUMN first_seen TEXT")
            db.execute("""CREATE TABLE IF NOT EXISTS meter_intervals (
                source TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT NOT NULL,
                day TEXT, gap INTEGER NOT NULL,
                sheets INTEGER NOT NULL, duplex INTEGER NOT NULL,
                impressions INTEGER NOT NULL, bw INTEGER NOT NULL, color INTEGER NOT NULL,
                a4_sheets INTEGER NOT NULL, a3_sheets INTEGER NOT NULL,
                unclassified_sheets INTEGER NOT NULL,
                PRIMARY KEY(source,ended_at)
            )""")

    def record(self, snapshot):
        stamp = snapshot.impressions.timestamp
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM meter_state WHERE source=?", (self.source,)).fetchone()
            resets = row["resets"] if row else 0
            if row and row["baseline"]:
                previous = decode(row["baseline"])
                start = previous.impressions.timestamp
                elapsed = (datetime.fromisoformat(stamp)-datetime.fromisoformat(start)).total_seconds()
                if elapsed <= 0:
                    return
                # A decrease in any cumulative counter invalidates continuity.
                try:
                    difference(previous.impressions, snapshot.impressions)
                    for service in ("printing","copying"):
                        difference(getattr(previous,service), getattr(snapshot,service))
                    if snapshot.sheets < previous.sheets or snapshot.duplex < previous.duplex:
                        raise PrinterError("Counter decreased")
                except PrinterError:
                    resets += 1
                else:
                    # Inconsistent transient readings retain the previous good baseline.
                    values = consumption(previous, snapshot)
                    day = local_day(stamp) if local_day(start) == local_day(stamp) else None
                    if values["sheets"] or values["impressions"] or elapsed > 2.5*self.interval:
                        db.execute("INSERT INTO meter_intervals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (self.source,start,stamp,day,int(elapsed>2.5*self.interval),
                             *(values[k] for k in METRICS)))
            db.execute("""INSERT INTO meter_state
                (source,baseline,last_success,last_attempt,error,resets,first_seen) VALUES (?,?,?,?,NULL,?,?)
                ON CONFLICT(source) DO UPDATE SET baseline=excluded.baseline,
                last_success=excluded.last_success,last_attempt=excluded.last_attempt,
                error=NULL,resets=excluded.resets,first_seen=COALESCE(meter_state.first_seen,excluded.first_seen)""",
                (self.source,encode(snapshot),stamp,stamp,resets,stamp))

    def fail(self, reason):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("""INSERT INTO meter_state(source,last_attempt,error) VALUES (?,?,?)
                ON CONFLICT(source) DO UPDATE SET last_attempt=excluded.last_attempt,error=excluded.error""",
                (self.source,now(),reason))

    def sample(self):
        try:
            if not hasattr(self, "_printer"):
                self._printer = SNMPPrinter.from_env()
            self.record(self._printer.read_billing())
        except (PrinterError, ValueError, KeyError) as exc:
            self.fail(str(exc))

    def report(self, day=None):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            row = db.execute("SELECT last_success,last_attempt,error,resets,first_seen FROM meter_state WHERE source=?",
                             (self.source,)).fetchone()
            columns = ",".join("COALESCE(SUM("+k+"),0) AS "+k for k in METRICS)
            condition, params = (" AND day=?", (self.source,day)) if day else ("",(self.source,))
            totals = dict(db.execute("SELECT "+columns+",COALESCE(SUM(gap),0) AS gaps "
                                    "FROM meter_intervals WHERE source=?"+condition,params).fetchone())
            unassigned = db.execute("SELECT COALESCE(SUM(sheets),0) FROM meter_intervals "
                                    "WHERE source=? AND day IS NULL",(self.source,)).fetchone()[0]
            first = db.execute("SELECT MIN(started_at) FROM meter_intervals WHERE source=?",
                               (self.source,)).fetchone()[0]
            covered = bool(row and row["first_seen"] and row["last_success"] and
                           (day is None or local_day(row["first_seen"]) <= day <= local_day(row["last_success"])))
            return dict(scope="physical_snmp", day=day, interval=self.interval, covered=covered,
                        state=dict(row) if row else None, first_interval=first,
                        cross_day_sheets=unassigned, **totals)
