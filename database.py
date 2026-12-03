"""SQLite persistence layer for the DLR Digital Twin.

Stores:
    - telemetry: raw sensor readings + computed DLR outputs
    - events:    alert / status-transition log for operator visibility

The database file lives in ./data and is ignored by git. On Render's
ephemeral filesystem it simply re-seeds with demo data on each deploy.
"""

import os
import sqlite3

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
DB_PATH = os.path.join(DATA_DIR, "telemetry.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS telemetry (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp      TEXT NOT NULL,
    device_id      TEXT,
    source         TEXT,
    conductor_temp REAL NOT NULL,
    ambient_temp   REAL NOT NULL,
    humidity       REAL,
    wind_speed     REAL NOT NULL,
    current_load   REAL NOT NULL,
    voltage_v      REAL,
    power_w        REAL,
    energy_kwh     REAL,
    pf             REAL,
    relay_tripped  INTEGER,
    gps_lat        REAL,
    gps_lon        REAL,
    gps_sats       INTEGER,
    static_rating  REAL NOT NULL,
    dynamic_rating REAL NOT NULL,
    capacity_gain_pct REAL,
    model_temp     REAL,
    sag_m          REAL,
    clearance_m    REAL,
    sag1_m         REAL,
    clearance1_m   REAL,
    cond1_status   TEXT,
    sag2_m         REAL,
    clearance2_m   REAL,
    cond2_status   TEXT,
    status         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    level     TEXT NOT NULL,
    message   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS simulation (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp      TEXT NOT NULL,
    phase_a_current REAL,
    phase_b_current REAL,
    phase_c_current REAL,
    phase_a_voltage REAL,
    phase_b_voltage REAL,
    phase_c_voltage REAL,
    voltage_v      REAL,
    power_w        REAL,
    ambient_temp   REAL,
    wind_speed     REAL,
    conductor_temp REAL,
    sag_m          REAL,
    clearance_m    REAL,
    static_rating  REAL,
    dynamic_rating REAL,
    capacity_gain_pct REAL,
    status         TEXT NOT NULL
);
"""

# Columns added after the first release of the schema. Older telemetry.db
# files are upgraded in place by _migrate() so no data is lost.
TELEMETRY_COLUMNS = {
    "device_id": "TEXT",
    "source": "TEXT",
    "voltage_v": "REAL",
    "power_w": "REAL",
    "energy_kwh": "REAL",
    "pf": "REAL",
    "relay_tripped": "INTEGER",
    "gps_lat": "REAL",
    "gps_lon": "REAL",
    "gps_sats": "INTEGER",
    "sag1_m": "REAL",
    "clearance1_m": "REAL",
    "cond1_status": "TEXT",
    "sag2_m": "REAL",
    "clearance2_m": "REAL",
    "cond2_status": "TEXT",
}

SIMULATION_COLUMNS = {
    "phase_a_voltage": "REAL",
    "phase_b_voltage": "REAL",
    "phase_c_voltage": "REAL",
}


def _connect():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _migrate(conn):
    """Add any columns missing from tables created by an older build."""
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(telemetry)")}
    for name, decl in TELEMETRY_COLUMNS.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE telemetry ADD COLUMN {name} {decl}")

    sim_existing = {row["name"] for row in conn.execute("PRAGMA table_info(simulation)")}
    for name, decl in SIMULATION_COLUMNS.items():
        if name not in sim_existing:
            conn.execute(f"ALTER TABLE simulation ADD COLUMN {name} {decl}")


def init_db():
    conn = _connect()
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()


def insert_telemetry(record: dict) -> int:
    conn = _connect()
    try:
        cur = conn.execute(
            """INSERT INTO telemetry
               (timestamp, device_id, source, conductor_temp, ambient_temp, humidity,
                wind_speed, current_load, voltage_v, power_w, energy_kwh, pf,
                relay_tripped, gps_lat, gps_lon, gps_sats, static_rating,
                dynamic_rating, capacity_gain_pct, model_temp, sag_m, clearance_m,
                sag1_m, clearance1_m, cond1_status, sag2_m, clearance2_m,
                cond2_status, status)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                record["timestamp"],
                record.get("device_id"),
                record.get("source"),
                record["conductor_temp"],
                record["ambient_temp"],
                record.get("humidity"),
                record["wind_speed"],
                record["current_load"],
                record.get("voltage_v"),
                record.get("power_w"),
                record.get("energy_kwh"),
                record.get("pf"),
                int(bool(record.get("relay_tripped"))) if record.get("relay_tripped") is not None else None,
                record.get("gps_lat"),
                record.get("gps_lon"),
                record.get("gps_sats"),
                record["static_rating"],
                record["dynamic_rating"],
                record.get("capacity_gain_pct"),
                record.get("model_temp"),
                record.get("sag_m"),
                record.get("clearance_m"),
                record.get("sag1_m"),
                record.get("clearance1_m"),
                record.get("cond1_status"),
                record.get("sag2_m"),
                record.get("clearance2_m"),
                record.get("cond2_status"),
                record["status"],
            ),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def purge_non_esp32() -> int:
    """Delete legacy demo/seed rows so only live ESP32 telemetry remains."""
    conn = _connect()
    try:
        cur = conn.execute(
            "DELETE FROM telemetry WHERE source IS NULL OR source <> 'esp32'"
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def insert_simulation(record: dict) -> int:
    conn = _connect()
    try:
        cur = conn.execute(
            """INSERT INTO simulation
               (timestamp, phase_a_current, phase_b_current, phase_c_current,
                phase_a_voltage, phase_b_voltage, phase_c_voltage,
                voltage_v, power_w, ambient_temp, wind_speed, conductor_temp,
                sag_m, clearance_m, static_rating, dynamic_rating,
                capacity_gain_pct, status)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                record["timestamp"],
                record.get("phase_a_current"),
                record.get("phase_b_current"),
                record.get("phase_c_current"),
                record.get("phase_a_voltage"),
                record.get("phase_b_voltage"),
                record.get("phase_c_voltage"),
                record.get("voltage_v"),
                record.get("power_w"),
                record.get("ambient_temp"),
                record.get("wind_speed"),
                record.get("conductor_temp"),
                record.get("sag_m"),
                record.get("clearance_m"),
                record.get("static_rating"),
                record.get("dynamic_rating"),
                record.get("capacity_gain_pct"),
                record["status"],
            ),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def latest_simulation():
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM simulation ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def simulation_history(limit: int = 60):
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM (SELECT * FROM simulation ORDER BY id DESC LIMIT ?) "
            "ORDER BY id ASC",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def insert_event(level: str, message: str):
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO events (timestamp, level, message) VALUES (?,?,?)",
            (message_timestamp(), level, message),
        )
        conn.commit()
    finally:
        conn.close()


def latest_telemetry():
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM telemetry ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def last_event_level():
    conn = _connect()
    try:
        row = conn.execute("SELECT level FROM events ORDER BY id DESC LIMIT 1").fetchone()
        return row["level"] if row else None
    finally:
        conn.close()


def history(limit: int = 60):
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM (SELECT * FROM telemetry ORDER BY id DESC LIMIT ?) "
            "ORDER BY id ASC",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def events(limit: int = 20):
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def count_telemetry():
    conn = _connect()
    try:
        return conn.execute("SELECT COUNT(*) AS c FROM telemetry").fetchone()["c"]
    finally:
        conn.close()


def _utcnow():
    from datetime import datetime

    return datetime.utcnow().isoformat(timespec="seconds") + "Z"


def message_timestamp():
    return _utcnow()
