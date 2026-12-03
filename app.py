"""
System Operator Digital Twin for Dynamic Line Rating - Flask Backend & REST API
==================================================
Serves the operator dashboard and exposes a REST API for:

    - ESP32 telemetry ingestion          POST /api/telemetry
    - Live / historical telemetry        GET  /api/telemetry/...
    - Dynamic Line Rating engine         GET  /api/dlr/...
    - Thermal sag & clearance            GET  /api/dlr/sag
    - 24h rating forecast                GET  /api/forecast
    - CSV export of history              GET  /api/telemetry/export
    - Interactive API docs               /docs

Run locally:  python app.py
Run on Render: gunicorn app:app
"""

import csv
import io
import math
import os
import random
from datetime import datetime, timedelta, timezone

from apiflask import APIFlask, Schema, fields
from marshmallow import EXCLUDE

from flask import Response, redirect, render_template, request, session, url_for

import database as db
import ai_engine as ai
import prototype_limits as proto
import weather_service as wx
from dlr_engine import WireDigitalTwin

app = APIFlask(
    __name__,
    title="System Operator Digital Twin for Dynamic Line Rating API",
    version="1.0.0",
    docs_ui="swagger-ui",
)
app.config["SPEC_FORMAT"] = "json"

# ----------------------------------------------------------------------
# Dashboard authentication
# ----------------------------------------------------------------------
app.secret_key = os.environ.get("SECRET_KEY", "zesco-dlr-dashboard-secret-change-me")
DASH_USER = os.environ.get("DASHBOARD_USER", "admin")
DASH_PASS = os.environ.get("DASHBOARD_PASS", "cbu123")

_PUBLIC_ENDPOINTS = {"login", "logout", "ingest_telemetry", "health", "static"}


@app.before_request
def require_login():
    """Protect the dashboard and read APIs; keep ESP32 ingestion open."""
    if request.path.startswith("/static/"):
        return None
    if request.endpoint in _PUBLIC_ENDPOINTS:
        return None
    if session.get("user"):
        return None
    if request.path.startswith("/api/"):
        return {"error": "authentication required"}, 401
    return redirect(url_for("login", next=request.path))

# ----------------------------------------------------------------------
# Active-line twin instance (IEEE 738 engine) calibrated to a real asset
#
# The twin reflects the currently selected transmission line. By default
# this is the flagship 330 kV Kabwe - Pensulo backbone (ACSR Bison, 298 km,
# 664 towers). Operators can switch lines via /api/lines/active.
# ----------------------------------------------------------------------
import network_assets as na

_ACTIVE_LINE_ID = "kabwe_pen"


def build_twin(line_id: str = None):
    """Construct a WireDigitalTwin for a given line id (or the active one)."""
    line_id = line_id or _ACTIVE_LINE_ID
    line_ = na.line(line_id)
    kw, spec = na.builds_twin(line_)
    return WireDigitalTwin(**kw)


twin = build_twin()

_ACTIVE_LINE = na.line(_ACTIVE_LINE_ID)


# ----------------------------------------------------------------------
# Schemas (used for API validation + auto OpenAPI docs)
# ----------------------------------------------------------------------
class TelemetryIn(Schema):
    class Meta:
        unknown = EXCLUDE

    # The ESP32 always sends these keys, but any sensor may report null.
    conductor_temp = fields.Float(
        allow_none=True, metadata={"description": "Conductor (wire) temp (deg C)"}
    )
    ambient_temp = fields.Float(
        allow_none=True, metadata={"description": "Ambient temp (deg C)"}
    )
    humidity = fields.Float(
        allow_none=True, load_default=50.0, metadata={"description": "Relative humidity (%)"}
    )
    wind_speed = fields.Float(
        allow_none=True, load_default=2.0, metadata={"description": "Wind speed (m/s)"}
    )
    current_load = fields.Float(
        allow_none=True, metadata={"description": "Line current (A)"}
    )

    # --- ESP32 PZEM-004T electrical measurements (optional) ---
    voltage_v = fields.Float(
        allow_none=True, load_default=0.0, metadata={"description": "Line voltage (V)"}
    )
    power_w = fields.Float(
        allow_none=True, load_default=0.0, metadata={"description": "Active power (W)"}
    )
    energy_kwh = fields.Float(
        allow_none=True, load_default=0.0, metadata={"description": "Cumulative energy (kWh)"}
    )
    pf = fields.Float(
        allow_none=True, load_default=0.0, metadata={"description": "Power factor"}
    )

    # --- ESP32 ultrasonic sag/clearance measurements (optional) ---
    pole_height_m = fields.Float(
        allow_none=True, metadata={"description": "Prototype pole height (m)"}
    )
    sag_m = fields.Float(
        allow_none=True, metadata={"description": "Worst-case measured sag (m)"}
    )
    clearance_m = fields.Float(
        allow_none=True, metadata={"description": "Worst-case ground clearance (m)"}
    )
    sag1_m = fields.Float(allow_none=True, metadata={"description": "Conductor 1 sag (m)"})
    clearance1_m = fields.Float(allow_none=True, metadata={"description": "Conductor 1 clearance (m)"})
    cond1_status = fields.String(allow_none=True, metadata={"description": "Conductor 1 band"})
    sag2_m = fields.Float(allow_none=True, metadata={"description": "Conductor 2 sag (m)"})
    clearance2_m = fields.Float(allow_none=True, metadata={"description": "Conductor 2 clearance (m)"})
    cond2_status = fields.String(allow_none=True, metadata={"description": "Conductor 2 band"})
    cond_status = fields.String(allow_none=True, metadata={"description": "Single-sensor band"})
    clearance_critical = fields.Boolean(
        load_default=False, metadata={"description": "Clearance critical on any conductor"}
    )

    # --- ESP32 GPS module (optional) ---
    gps_lat = fields.Float(allow_none=True, metadata={"description": "GPS latitude (deg)"})
    gps_lon = fields.Float(allow_none=True, metadata={"description": "GPS longitude (deg)"})
    gps_sats = fields.Integer(allow_none=True, metadata={"description": "GPS satellites"})
    gps_valid = fields.Boolean(load_default=False, metadata={"description": "GPS fix valid"})

    # --- ESP32 protection relay state (optional) ---
    relay_tripped = fields.Boolean(
        load_default=False, metadata={"description": "Protection relay tripped"}
    )

    # --- Device identity (optional) ---
    device_id = fields.String(
        load_default="esp32-node-01", metadata={"description": "Sensor node id"}
    )


class TelemetryOut(Schema):
    id = fields.Integer()
    timestamp = fields.String()
    device_id = fields.String()
    source = fields.String()
    conductor_temp = fields.Float()
    ambient_temp = fields.Float()
    humidity = fields.Float()
    wind_speed = fields.Float()
    current_load = fields.Float()
    voltage_v = fields.Float()
    power_w = fields.Float()
    energy_kwh = fields.Float()
    pf = fields.Float()
    relay_tripped = fields.Boolean()
    gps_lat = fields.Float()
    gps_lon = fields.Float()
    gps_sats = fields.Integer()
    static_rating = fields.Float()
    dynamic_rating = fields.Float()
    capacity_gain_pct = fields.Float()
    model_temp = fields.Float()
    sag_m = fields.Float()
    clearance_m = fields.Float()
    sag1_m = fields.Float()
    clearance1_m = fields.Float()
    cond1_status = fields.String()
    sag2_m = fields.Float()
    clearance2_m = fields.Float()
    cond2_status = fields.String()
    status = fields.String()


class SimulationIn(Schema):
    class Meta:
        unknown = EXCLUDE

    phase_a_current = fields.Float(load_default=5.0, metadata={"description": "Phase A current (A)"})
    phase_b_current = fields.Float(load_default=5.0, metadata={"description": "Phase B current (A)"})
    phase_c_current = fields.Float(load_default=5.0, metadata={"description": "Phase C current (A)"})
    phase_a_voltage = fields.Float(allow_none=True, metadata={"description": "Phase A voltage (V)"})
    phase_b_voltage = fields.Float(allow_none=True, metadata={"description": "Phase B voltage (V)"})
    phase_c_voltage = fields.Float(allow_none=True, metadata={"description": "Phase C voltage (V)"})
    ambient_temp = fields.Float(load_default=26.0, metadata={"description": "Ambient temp (deg C)"})
    wind_speed = fields.Float(load_default=2.0, metadata={"description": "Wind speed (m/s)"})
    conductor_temp = fields.Float(allow_none=True, metadata={"description": "Conductor temp (deg C)"})
    sag_m = fields.Float(allow_none=True, metadata={"description": "Sag (m)"})
    clearance_m = fields.Float(allow_none=True, metadata={"description": "Clearance (m)"})


class SimulationOut(Schema):
    id = fields.Integer()
    timestamp = fields.String()
    phase_a_current = fields.Float()
    phase_b_current = fields.Float()
    phase_c_current = fields.Float()
    phase_a_voltage = fields.Float()
    phase_b_voltage = fields.Float()
    phase_c_voltage = fields.Float()
    voltage_v = fields.Float()
    power_w = fields.Float()
    ambient_temp = fields.Float()
    wind_speed = fields.Float()
    conductor_temp = fields.Float()
    sag_m = fields.Float()
    clearance_m = fields.Float()
    static_rating = fields.Float()
    dynamic_rating = fields.Float()
    capacity_gain_pct = fields.Float()
    status = fields.String()


class HealthOut(Schema):
    status = fields.String()
    time = fields.String()
    readings = fields.Integer()
    twin = fields.Dict()


class EventOut(Schema):
    id = fields.Integer()
    timestamp = fields.String()
    level = fields.String()
    message = fields.String()


# ----------------------------------------------------------------------
# Startup: create the schema and upgrade older databases.
#
# No demo/synthetic readings are generated - every value shown on the
# dashboard originates from the ESP32 sensor node via POST /api/telemetry.
# ----------------------------------------------------------------------
db.init_db()
_removed = db.purge_non_esp32()
if _removed:
    db.insert_event("INFO", f"Removed {_removed} legacy demo rows - ESP32 data only")
if db.count_telemetry() == 0:
    db.insert_event("INFO", "System initialised - waiting for ESP32 telemetry")


# ----------------------------------------------------------------------
# Authentication routes
# ----------------------------------------------------------------------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        if username == DASH_USER and password == DASH_PASS:
            session["user"] = username
            nxt = request.args.get("next") or request.form.get("next") or url_for("index")
            if not nxt.startswith("/"):
                nxt = url_for("index")
            return redirect(nxt)
        return render_template("login.html", error="Invalid username or password"), 401

    if session.get("user"):
        return redirect(url_for("index"))
    return render_template("login.html", error=None)


@app.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ----------------------------------------------------------------------
# Page routes
# ----------------------------------------------------------------------
@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/health")
@app.output(HealthOut)
def health():
    return {
        "status": "ok",
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "readings": db.count_telemetry(),
        "twin": {
            "static_rating_a": proto.STATIC_LIMIT_A,
            "trip_limit_a": proto.TRIP_LIMIT_A,
            "max_temp_c": proto.TEMP_MAX_C,
            "line_static_rating_a": twin.static_rating,
            "line_max_temp_c": twin.max_temp,
            "span_m": twin.span_length,
            "standard": "IEEE Std 738 (prototype-scaled)",
            "active_line": _ACTIVE_LINE["name"],
            "conductor": _ACTIVE_LINE["conductor"],
            "voltage_kv": _ACTIVE_LINE["voltage_kv"],
            "prototype": proto.summary(),
        },
    }


# ----------------------------------------------------------------------
# Line-asset registry
# ----------------------------------------------------------------------
@app.get("/api/lines")
def list_lines():
    """All registered ZESCO transmission line segments (330 kV + 66 kV)."""
    lines = na.all_lines()
    return {
        "lines": lines,
        "active_line": _ACTIVE_LINE_ID,
        "voltage_levels": [330, 66],
    }


@app.get("/api/lines/<line_id>")
def get_line(line_id: str):
    """Details + calibrated twin parameters for a single line segment."""
    try:
        line_ = na.line(line_id)
    except KeyError:
        return {"error": f"Unknown line: {line_id}"}, 404
    kw, spec = na.builds_twin(line_)
    return {
        "line": line_,
        "conductor": spec,
        "twin_params": kw,
        "is_active": line_id == _ACTIVE_LINE_ID,
    }


@app.post("/api/lines/active")
def set_active_line():
    """Switch the digital twin to monitor a different line segment."""
    line_id = (request.args.get("line_id") or (request.get_json(silent=True) or {}).get("line_id"))
    if not line_id:
        return {"error": "line_id is required"}, 400
    try:
        na.line(line_id)
    except KeyError:
        return {"error": f"Unknown line: {line_id}"}, 404

    global twin, _ACTIVE_LINE, _ACTIVE_LINE_ID
    _ACTIVE_LINE_ID = line_id
    _ACTIVE_LINE = na.line(line_id)
    twin = build_twin(line_id)
    db.insert_event("INFO", f"Active line switched to {_ACTIVE_LINE['name']}")
    return {
        "active_line": _ACTIVE_LINE_ID,
        "line": _ACTIVE_LINE,
        "static_rating_a": proto.STATIC_LIMIT_A,
        "max_temp_c": proto.TEMP_MAX_C,
        "span_m": twin.span_length,
        "prototype": proto.summary(),
    }


# ----------------------------------------------------------------------
# National network overview
# ----------------------------------------------------------------------
@app.get("/api/network")
def network_overview():
    """National transmission network overview for Zambia.

    Returns every registered line grouped by voltage level, with origin /
    destination substations, status, length, towers and conductor, plus
    aggregate statistics per voltage level and for the whole country.
    """
    lines = na.all_lines()
    voltage_levels = {}
    for ln in lines:
        level = voltage_levels.setdefault(
            ln["voltage_kv"],
            {"voltage_kv": ln["voltage_kv"], "count": 0, "total_km": 0.0, "towers": 0, "lines": []},
        )
        level["count"] += 1
        level["total_km"] += ln["length_km"] or 0.0
        level["towers"] += ln["towers"] or 0
        # Compact line payload for the table
        level["lines"].append(
            {
                "id": ln["id"],
                "name": ln["name"],
                "origin": ln["origin"],
                "destination": ln["destination"],
                "status": ln["status"],
                "voltage_kv": ln["voltage_kv"],
                "conductor": ln["conductor"],
                "length_km": ln["length_km"],
                "towers": ln["towers"],
                "commissioned": ln["commissioned"],
                "builder": ln.get("builder", ""),
                "route": ln["route"],
            }
        )

    totals = {
        "count": len(lines),
        "total_km": round(sum((l["length_km"] or 0) for l in lines), 1),
        "towers": sum((l["towers"] or 0) for l in lines),
    }
    # Status breakdown across the whole network
    status_counts = {}
    for l in lines:
        status_counts[l["status"]] = status_counts.get(l["status"], 0) + 1

    ordered = sorted(voltage_levels.values(), key=lambda v: -v["voltage_kv"])

    return {
        "active_line": _ACTIVE_LINE_ID,
        "totals": totals,
        "status_counts": status_counts,
        "voltage_levels": ordered,
    }


# ----------------------------------------------------------------------
# Telemetry ingestion
# ----------------------------------------------------------------------
def _num(value, default=0.0):
    """Coerce an optional / null JSON number to a finite float."""
    try:
        if value is None:
            return default
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def _sensor_band(sag, clearance):
    """Derive the NORMAL / WARNING / CRITICAL band for one ultrasonic sensor."""
    if sag is None and clearance is None:
        return "UNKNOWN"
    if (sag is not None and sag >= proto.SAG_CRIT_M) or (
        clearance is not None and clearance <= proto.CLEARANCE_CRIT_M
    ):
        return "CRITICAL"
    if (sag is not None and sag >= proto.SAG_WARN_M) or (
        clearance is not None and clearance <= proto.CLEARANCE_WARN_M
    ):
        return "WARNING"
    return "NORMAL"


def _sanitize_row(row):
    """Normalise a stored telemetry row to prototype scale.

    Older rows may contain the transmission-line model sag (metres) or the
    595 A line rating. Values that cannot belong to a 0.40 m rig are dropped,
    and the static/dynamic ratings + status are recomputed with the prototype
    bands so the dashboard never shows a false CRITICAL.
    """
    if not row:
        return row
    sag = row.get("sag_m")
    clearance = row.get("clearance_m")
    if sag is not None and sag > 1.0:
        sag = None
    if clearance is not None and clearance > 1.0:
        clearance = None
    row["sag_m"] = sag
    row["clearance_m"] = clearance

    for idx in (1, 2):
        s_key, c_key, st_key = f"sag{idx}_m", f"clearance{idx}_m", f"cond{idx}_status"
        s_val = row.get(s_key)
        c_val = row.get(c_key)
        if s_val is not None and s_val > 1.0:
            s_val = None
        if c_val is not None and c_val > 1.0:
            c_val = None
        row[s_key] = s_val
        row[c_key] = c_val
        row[st_key] = _sensor_band(s_val, c_val)

    dynamic = proto.dynamic_rating(
        row.get("conductor_temp"),
        row.get("ambient_temp"),
        row.get("wind_speed"),
        sag,
        clearance,
    )
    row["static_rating"] = proto.STATIC_LIMIT_A
    row["dynamic_rating"] = dynamic
    row["capacity_gain_pct"] = proto.capacity_gain_pct(dynamic)
    row["status"] = proto.classify(
        row.get("current_load"),
        row.get("conductor_temp"),
        dynamic,
        sag,
        clearance,
        bool(row.get("relay_tripped")),
    )
    return row


@app.post("/api/telemetry")
@app.input(TelemetryIn)
@app.output(TelemetryOut, status_code=201)
def ingest_telemetry(json_data: dict):
    """Ingest a live sensor reading from the ESP32 node.

    The DLR engine computes the static/dynamic ratings and operating status
    from the ESP32's measurements. The sag and ground clearance reported by
    the ESP32 ultrasonic sensors are stored verbatim (the thermal model is
    only used as a fallback when the node does not supply them).
    """
    current = _num(json_data.get("current_load"), 0.0)
    ambient = _num(json_data.get("ambient_temp"), 25.0)
    wind = _num(json_data.get("wind_speed"), 2.0)
    conductor = json_data.get("conductor_temp")
    conductor = None if conductor is None else _num(conductor, 0.0)

    rec = twin.evaluate(
        current=current,
        ambient=ambient,
        wind_speed=wind,
        measured_temp=conductor,
    )
    # Use ONLY the physical ESP32 measurements. Never fall back to the
    # transmission-line model sag (~metres) for this 0.40 m prototype rig,
    # otherwise a missing ultrasonic echo looks like a critical sag.
    rec["sag_m"] = (
        round(_num(json_data.get("sag_m")), 3)
        if json_data.get("sag_m") is not None
        else None
    )
    rec["clearance_m"] = (
        round(_num(json_data.get("clearance_m")), 3)
        if json_data.get("clearance_m") is not None
        else None
    )
    # Per-conductor (per ultrasonic sensor) readings
    for key in ("sag1_m", "clearance1_m", "sag2_m", "clearance2_m"):
        value = json_data.get(key)
        rec[key] = round(_num(value), 3) if value is not None else None
    # Single-sensor firmware: mirror the one reading into sensor slot 1.
    if rec["sag1_m"] is None and rec["sag_m"] is not None:
        rec["sag1_m"] = rec["sag_m"]
    if rec["clearance1_m"] is None and rec["clearance_m"] is not None:
        rec["clearance1_m"] = rec["clearance_m"]
    rec["cond1_status"] = _sensor_band(rec["sag1_m"], rec["clearance1_m"])
    rec["cond2_status"] = _sensor_band(rec["sag2_m"], rec["clearance2_m"])

    rec["timestamp"] = db.message_timestamp()
    rec["device_id"] = json_data.get("device_id")
    rec["source"] = "esp32"
    rec["humidity"] = json_data.get("humidity")
    rec["voltage_v"] = _num(json_data.get("voltage_v"), 0.0)
    rec["power_w"] = _num(json_data.get("power_w"), 0.0)
    rec["energy_kwh"] = _num(json_data.get("energy_kwh"), 0.0)
    rec["pf"] = _num(json_data.get("pf"), 0.0)
    rec["relay_tripped"] = bool(json_data.get("relay_tripped")) or bool(
        json_data.get("clearance_critical")
    )
    lat = json_data.get("gps_lat")
    lon = json_data.get("gps_lon")
    rec["gps_lat"] = None if lat is None else _num(lat, 0.0)
    rec["gps_lon"] = None if lon is None else _num(lon, 0.0)
    rec["gps_sats"] = json_data.get("gps_sats")

    # Rescale the transmission-line ampacity to safe prototype bands.
    proto.apply(rec)
    rec["id"] = db.insert_telemetry(rec)

    _log_status_event(rec)
    return rec


def _log_status_event(rec: dict):
    status = rec["status"]
    if status == "OK":
        return
    last_level = db.last_event_level()
    if last_level == status:
        return

    sag_txt = "n/a" if rec.get("sag_m") is None else f"{rec['sag_m']} m"
    clr_txt = "n/a" if rec.get("clearance_m") is None else f"{rec['clearance_m']} m"
    temp_txt = "n/a" if rec.get("conductor_temp") is None else f"{rec['conductor_temp']} C"
    detail = (
        f"load {rec['current_load']} A, dynamic limit {rec['dynamic_rating']} A, "
        f"conductor {temp_txt}, sag {sag_txt}, clearance {clr_txt}"
    )

    if status == "CRITICAL":
        msg = f"CRITICAL: {detail}. Reduce load immediately."
    else:
        msg = f"WARNING: {detail}. Approaching a prototype limit."
    db.insert_event(status, msg)


# ----------------------------------------------------------------------
# Telemetry reads
# ----------------------------------------------------------------------
@app.get("/api/telemetry/latest")
@app.output(TelemetryOut)
def latest_telemetry():
    """Latest processed sensor reading (or the last seeded point)."""
    row = db.latest_telemetry()
    if row is None:
        return {"status": "OK"}
    return _sanitize_row(row)


@app.get("/api/device/status")
def device_status():
    """Live health of the ESP32 sensor node.

    The node is considered online when its most recent telemetry arrived
    within the last 30 seconds (the firmware posts every 5 seconds).
    """
    row = _sanitize_row(db.latest_telemetry())
    now = datetime.now(timezone.utc)
    age = None
    online = False
    if row and row.get("timestamp"):
        try:
            ts = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
            age = round((now - ts).total_seconds(), 1)
            online = age <= 30
        except ValueError:
            pass

    return {
        "device_id": row.get("device_id") if row else None,
        "source": row.get("source") if row else None,
        "online": online,
        "last_seen": row.get("timestamp") if row else None,
        "age_seconds": age,
        "readings": db.count_telemetry(),
        "latest": row,
    }


@app.get("/api/telemetry/history")
@app.output(TelemetryOut(many=True))
def telemetry_history():
    """Rolling telemetry history, newest first, up to `limit` rows."""
    limit = min(int(request.args.get("limit", 60)), 500)
    rows = db.history(limit)
    return [_sanitize_row(r) for r in reversed(rows)]


@app.get("/api/telemetry/events")
@app.output(EventOut(many=True))
def telemetry_events():
    """Alert / status-transition event log."""
    return db.events(int(request.args.get("limit", 20)))


@app.get("/api/telemetry/export")
def telemetry_export():
    """Download the full telemetry history as CSV."""
    rows = db.history(1000)
    buf = io.StringIO()
    fieldnames = [
        "timestamp", "conductor_temp", "ambient_temp", "humidity",
        "wind_speed", "current_load", "static_rating", "dynamic_rating",
        "capacity_gain_pct", "model_temp", "sag_m", "clearance_m", "status",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows({k: row.get(k) for k in fieldnames} for row in rows)
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=dlr_telemetry.csv"},
    )


# ----------------------------------------------------------------------
# 3-phase line simulation (separate demo data, never mixed with live ESP32)
# ----------------------------------------------------------------------
@app.post("/api/simulation/telemetry")
@app.input(SimulationIn)
@app.output(SimulationOut, status_code=201)
def simulate_reading(json_data: dict):
    """Generate and store a tagged 3-phase simulation using the selected line.

    Conditions are judged per phase against the active line's static and
    dynamic ampacity (not the single-phase prototype 12 A limits).
    """
    ia = _num(json_data.get("phase_a_current"), 0.0)
    ib = _num(json_data.get("phase_b_current"), 0.0)
    ic = _num(json_data.get("phase_c_current"), 0.0)
    ambient = _num(json_data.get("ambient_temp"), 26.0)
    wind = _num(json_data.get("wind_speed"), 2.0)
    worst = max(ia, ib, ic)

    # Per-phase voltage defaults to the selected line's phase voltage.
    phase_v = _ACTIVE_LINE["voltage_kv"] * 1000.0 / math.sqrt(3.0)
    va = json_data.get("phase_a_voltage")
    vb = json_data.get("phase_b_voltage")
    vc = json_data.get("phase_c_voltage")
    va = phase_v if va is None else _num(va, phase_v)
    vb = phase_v if vb is None else _num(vb, phase_v)
    vc = phase_v if vc is None else _num(vc, phase_v)

    static = twin.static_rating
    max_temp = twin.max_temp
    dynamic = twin.calculate_dynamic_rating(ambient, wind)

    conductor = json_data.get("conductor_temp")
    if conductor is None or float(conductor) <= 0:
        conductor = twin.predict_temperature(worst, ambient, wind)
    conductor = round(_num(conductor, ambient), 2)

    sag = json_data.get("sag_m")
    sag = twin.estimate_sag(conductor) if sag is None else round(_num(sag), 3)
    clearance = json_data.get("clearance_m")
    clearance = (
        twin.estimate_clearance(conductor)
        if clearance is None
        else round(_num(clearance), 3)
    )

    # 3-phase judgement: worst phase vs the selected line's ratings.
    if worst > dynamic or conductor > max_temp:
        status = "CRITICAL"
    elif worst > static:
        status = "WARNING"
    else:
        status = "OK"

    pf = 0.95
    power = (va * ia + vb * ib + vc * ic) * pf
    rec = {
        "timestamp": db.message_timestamp(),
        "phase_a_current": round(ia, 2),
        "phase_b_current": round(ib, 2),
        "phase_c_current": round(ic, 2),
        "phase_a_voltage": round(va, 1),
        "phase_b_voltage": round(vb, 1),
        "phase_c_voltage": round(vc, 1),
        "voltage_v": round((va + vb + vc) / 3.0, 1),
        "power_w": round(power, 1),
        "ambient_temp": round(ambient, 1),
        "wind_speed": round(wind, 1),
        "conductor_temp": conductor,
        "sag_m": sag,
        "clearance_m": clearance,
        "static_rating": static,
        "dynamic_rating": dynamic,
        "capacity_gain_pct": twin.capacity_gain_pct(dynamic, static),
        "status": status,
    }
    rec["id"] = db.insert_simulation(rec)
    return rec


@app.get("/api/simulation/latest")
@app.output(SimulationOut)
def simulation_latest():
    row = db.latest_simulation()
    return row or {"status": "OK"}


@app.get("/api/simulation/history")
@app.output(SimulationOut(many=True))
def simulation_history():
    limit = min(int(request.args.get("limit", 60)), 500)
    return db.simulation_history(limit)


# ----------------------------------------------------------------------
# DLR engine endpoints
# ----------------------------------------------------------------------
@app.get("/api/dlr/rating")
@app.output(TelemetryOut)
def dlr_rating():
    """Dynamic ampacity under given weather conditions."""
    ambient = float(request.args.get("ambient", 25.0))
    wind = float(request.args.get("wind", 2.0))
    current = float(request.args.get("current", 2.0))
    rec = proto.apply(twin.evaluate(current, ambient, wind))
    return rec


@app.get("/api/dlr/calculate")
@app.output(TelemetryOut)
def dlr_calculate():
    """Forward twin: predicted conductor temperature for a load + weather."""
    ambient = float(request.args.get("ambient", 25.0))
    wind = float(request.args.get("wind", 2.0))
    current = float(request.args.get("current", 2.5))
    temp = twin.predict_temperature(current, ambient, wind)
    rec = proto.apply(twin.evaluate(current, ambient, wind, measured_temp=temp))
    return rec


@app.get("/api/dlr/sag")
@app.output(TelemetryOut)
def dlr_sag():
    """Thermal sag & ground clearance at a given conductor temperature."""
    temp = float(request.args.get("temp", 40.0))
    ambient = float(request.args.get("ambient", 25.0))
    wind = float(request.args.get("wind", 2.0))
    rec = proto.apply(twin.evaluate(2.0, ambient, wind, measured_temp=temp))
    return rec


# ----------------------------------------------------------------------
# 24h rating forecast
# ----------------------------------------------------------------------
@app.get("/api/forecast")
def rating_forecast():
    """24-hour DLR outlook for planning / operator awareness.

    Uses a real weather forecast from Open-Meteo when available, and
    falls back to a synthetic diurnal profile if the API is unreachable.
    """
    now = datetime.now(timezone.utc)
    hours = []
    ambient_curve = []
    wind_curve = []
    humidity_curve = []
    solar_curve = []
    rating_curve = []
    source = "synthetic"
    data_items = None

    try:
        data_items = wx.fetch_forecast()
        source = "open-meteo"
    except wx.WeatherFetchError:
        pass

    if data_items:
        for i, item in enumerate(data_items):
            hours.append(item["hour"])
            ambient = item["ambient"]
            wind = item["wind"]
            humidity = item["humidity"]
            solar = item["solar_radiation"]
            # Prototype DLR: assume conductor sits ~20 degC above ambient.
            rating = proto.dynamic_rating(ambient + 20.0, ambient, wind)
            ambient_curve.append(round(ambient, 1))
            wind_curve.append(round(wind, 1))
            humidity_curve.append(round(humidity, 1))
            solar_curve.append(round(solar, 1))
            rating_curve.append(rating)
    else:
        # Fallback: synthetic diurnal profile
        for i in range(24):
            hours.append((now + timedelta(hours=i)).strftime("%H:%M"))
            hour_of_day = (now + timedelta(hours=i)).hour
            ambient = 20.0 + 9.0 * math.sin(math.pi * (hour_of_day - 6.0) / 12.0)
            ambient = max(14.0, min(38.0, ambient + random.uniform(-1.5, 1.5)))
            wind = 2.0 + 1.6 * math.sin(math.pi * (hour_of_day - 9.0) / 10.0)
            wind = max(0.5, wind + random.uniform(-0.7, 0.7))
            rating = proto.dynamic_rating(ambient + 20.0, ambient, wind)
            ambient_curve.append(round(ambient, 1))
            wind_curve.append(round(wind, 1))
            humidity_curve.append(round(55.0, 1))
            solar_curve.append(0.0)
            rating_curve.append(rating)

    return {
        "hours": hours,
        "ambient": ambient_curve,
        "wind": wind_curve,
        "humidity": humidity_curve,
        "solar_radiation": solar_curve,
        "dynamic_rating": rating_curve,
        "static_rating": proto.STATIC_LIMIT_A,
        "trip_limit_a": proto.TRIP_LIMIT_A,
        "max_temp": proto.TEMP_MAX_C,
        "source": source,
        "mode": "prototype",
    }


# ----------------------------------------------------------------------
# AI / analytics endpoints
# ----------------------------------------------------------------------
def _recent_records(limit=60):
    return [_sanitize_row(r) for r in db.history(limit)]


@app.get("/api/ai/insights")
def ai_insights():
    """Natural-language situational-awareness insights from the twin."""
    return {"insights": ai.generate_insights(_recent_records(), twin)}


@app.get("/api/ai/forecast")
def ai_forecast():
    """AI trend forecast of load, weather, temperature and dynamic rating."""
    horizon = int(request.args.get("horizon", 60))
    step = int(request.args.get("step", 5))
    return ai.forecast(_recent_records(), twin, horizon_min=horizon, step_min=step) or {
        "message": "Not enough history yet"
    }


@app.get("/api/ai/anomalies")
def ai_anomalies():
    """Detected sensor anomalies / physics mismatches."""
    return {"anomalies": ai.detect_anomalies(_recent_records(), twin)}


@app.get("/api/ai/risk")
def ai_risk():
    """Overload risk score & band over the forecast horizon."""
    return ai.assess_risk(_recent_records(), twin)


@app.get("/api/site")
def site_info():
    """Active line site / asset metadata for the map.

    Reflects the currently selected line segment: its corridor route,
    conductor, voltage, static rating and span.
    """
    route = _ACTIVE_LINE.get("route") or [
        {"lat": ai.SITE_LAT, "lon": ai.SITE_LON},
    ]
    # Center the map on the rough centroid of the route
    lats = [p[0] for p in route]
    lons = [p[1] for p in route]
    c_lat = sum(lats) / len(lats)
    c_lon = sum(lons) / len(lons)
    # Zoom based on line length: longer lines need a wider view
    length_km = _ACTIVE_LINE.get("length_km") or 0
    if length_km >= 300:
        zoom = 5
    elif length_km >= 150:
        zoom = 6
    elif length_km >= 60:
        zoom = 7
    else:
        zoom = 8
    route_serialisable = [{"lat": p[0], "lon": p[1]} for p in route]

    latest = db.latest_telemetry()
    device_gps = None
    if (
        latest
        and latest.get("gps_lat") is not None
        and latest.get("gps_lon") is not None
        and (latest.get("gps_lat") or latest.get("gps_lon"))
    ):
        device_gps = {
            "lat": latest["gps_lat"],
            "lon": latest["gps_lon"],
            "satellites": latest.get("gps_sats"),
        }

    return {
        "name": _ACTIVE_LINE["name"],
        "line_id": _ACTIVE_LINE_ID,
        "voltage_kv": _ACTIVE_LINE["voltage_kv"],
        "conductor": _ACTIVE_LINE["conductor"],
        "length_km": length_km,
        "towers": _ACTIVE_LINE.get("towers"),
        "commissioned": _ACTIVE_LINE.get("commissioned"),
        "lat": c_lat,
        "lon": c_lon,
        "zoom": zoom,
        "span_m": twin.span_length,
        "static_rating_a": proto.STATIC_LIMIT_A,
        "trip_limit_a": proto.TRIP_LIMIT_A,
        "max_temp_c": proto.TEMP_MAX_C,
        "prototype": proto.summary(),
        "device_gps": device_gps,
        "openinframap_url": f"https://openinframap.org/#{zoom}/{c_lat}/{c_lon}",
        "route": route_serialisable,
    }


class AssistantIn(Schema):
    query = fields.String(required=True, metadata={"description": "Natural-language question"})


class AssistantOut(Schema):
    answer = fields.String()
    mode = fields.String()


@app.post("/api/ai/assistant")
@app.input(AssistantIn)
@app.output(AssistantOut)
def ai_assistant(json_data: dict):
    """Ask the AI assistant a natural-language question."""
    answer = ai.assistant(json_data["query"], _recent_records(), twin)
    mode = "llm" if os.environ.get("OPENAI_API_KEY") else "builtin"
    return {"answer": answer, "mode": mode}


@app.get("/api")
def api_index():
    return {
        "name": "System Operator Digital Twin for Dynamic Line Rating API",
        "version": "1.0.0",
        "docs": "/docs",
        "endpoints": {
            "health": "/api/health",
            "ingest_telemetry": "POST /api/telemetry",
            "device_status": "/api/device/status",
            "simulation_ingest": "POST /api/simulation/telemetry",
            "simulation_latest": "/api/simulation/latest",
            "latest": "/api/telemetry/latest",
            "history": "/api/telemetry/history",
            "events": "/api/telemetry/events",
            "csv_export": "/api/telemetry/export",
            "dlr_rating": "/api/dlr/rating",
            "dlr_calculate": "/api/dlr/calculate",
            "dlr_sag": "/api/dlr/sag",
            "forecast": "/api/forecast",
            "lines": "/api/lines",
            "get_line": "/api/lines/<line_id>",
            "set_active_line": "POST /api/lines/active",
            "network_overview": "/api/network",
            "ai_insights": "/api/ai/insights",
            "ai_forecast": "/api/ai/forecast",
            "ai_anomalies": "/api/ai/anomalies",
            "ai_risk": "/api/ai/risk",
            "ai_assistant": "POST /api/ai/assistant",
            "site": "/api/site",
        },
    }


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
