"""Prototype (benchtop) rating limits and status bands.

The transmission-line IEEE 738 engine produces ampacities in the hundreds
of amperes, which is meaningless for a 0.40 m demonstration rig protected by
a 800 A relay. This module rescales the operational limits to safe prototype
levels while preserving clear Normal / Warning / Critical bands.

Bands (conductor max 75 degC):
    Normal    : load <= 10.0 A, temp <= 50 degC, sag <= 0.08 m
    Warning   : load 10.1-12.0 A, temp 50-75 degC, sag 0.08-0.12 m
    Critical  : load > 12.0 A (static) or > dynamic rating, temp > 75 degC,
                sag >= 0.12 m, or the relay has tripped.

Tune the constants below for your rig. Set STATIC_LIMIT_A to 5.0 and scale
DLR_MIN/MAX to 2-8 A if you demo with a small resistive load.
"""

STATIC_LIMIT_A = 12.0   # fixed prototype static rating
TRIP_LIMIT_A = 800.0    # ESP32 relay hard trip
DLR_MIN_A = 6.0         # hottest / worst-sag dynamic rating
DLR_MAX_A = 15.0        # coolest / healthy-sag dynamic rating

TEMP_MAX_C = 75.0       # hard conductor limit
TEMP_WARN_C = 50.0      # start of warning band
TEMP_PREALARM_C = 65.0  # high-temp pre-alarm zone

SAG_WARN_M = 0.08
SAG_CRIT_M = 0.14
# Ground clearance for the 0.40 m prototype pole (matches the ESP32 firmware)
CLEARANCE_WARN_M = 0.32
CLEARANCE_CRIT_M = 0.26

CURRENT_WARN_A = 10.0   # warning band begins here


def _clamp(value, low, high):
    return max(low, min(high, value))


def dynamic_rating(conductor_temp, ambient_temp, wind_speed=None, sag_m=None, clearance_m=None):
    """Prototype DLR ampacity (A), derated by conductor heat and sag.

    Cool (<= 45 degC) with low sag (<= 0.08 m) gives up to DLR_MAX_A;
    approaching TEMP_MAX_C or rising sag derates smoothly down to DLR_MIN_A.
    """
    if conductor_temp is None:
        conductor_temp = ambient_temp or 25.0
    temp = _clamp(float(conductor_temp), 0.0, 150.0)

    if temp <= 45.0:
        thermal = 1.0
    elif temp >= TEMP_MAX_C:
        thermal = 0.4
    else:
        thermal = 1.0 - 0.6 * (temp - 45.0) / (TEMP_MAX_C - 45.0)

    sag = float(sag_m) if sag_m is not None else 0.0
    if sag <= SAG_WARN_M:
        sag_factor = 1.0
    elif sag >= 0.20:
        sag_factor = 0.4
    else:
        sag_factor = 1.0 - 0.6 * (sag - SAG_WARN_M) / (0.20 - SAG_WARN_M)

    factor = min(thermal, sag_factor)
    return round(_clamp(DLR_MAX_A * factor, DLR_MIN_A, DLR_MAX_A), 1)


def capacity_gain_pct(dynamic_a):
    if STATIC_LIMIT_A <= 0:
        return 0.0
    return round(((dynamic_a - STATIC_LIMIT_A) / STATIC_LIMIT_A) * 100.0, 1)


def classify(current, conductor_temp, dynamic_a, sag_m=None, clearance_m=None, relay_tripped=False):
    """Return 'OK', 'WARNING' or 'CRITICAL' for the prototype rig."""
    current = float(current or 0.0)
    temp = float(conductor_temp or 0.0)
    sag = float(sag_m) if sag_m is not None else 0.0
    clearance = float(clearance_m) if clearance_m is not None else None

    critical = (
        relay_tripped
        or current > STATIC_LIMIT_A
        or current > dynamic_a
        or temp > TEMP_MAX_C
        or sag >= SAG_CRIT_M
        or (clearance is not None and clearance <= CLEARANCE_CRIT_M)
    )
    if critical:
        return "CRITICAL"

    warning = (
        current >= CURRENT_WARN_A
        or temp >= TEMP_WARN_C
        or sag >= SAG_WARN_M
        or (clearance is not None and clearance <= CLEARANCE_WARN_M)
        or current >= dynamic_a * 0.9
    )
    if warning:
        return "WARNING"
    return "OK"


def apply(rec):
    """Overwrite a twin.evaluate() snapshot with prototype ratings/bands."""
    dynamic = dynamic_rating(
        rec.get("conductor_temp"),
        rec.get("ambient_temp"),
        rec.get("wind_speed"),
        rec.get("sag_m"),
        rec.get("clearance_m"),
    )
    rec["static_rating"] = STATIC_LIMIT_A
    rec["dynamic_rating"] = dynamic
    rec["capacity_gain_pct"] = capacity_gain_pct(dynamic)
    rec["status"] = classify(
        rec.get("current_load"),
        rec.get("conductor_temp"),
        dynamic,
        rec.get("sag_m"),
        rec.get("clearance_m"),
        bool(rec.get("relay_tripped", False)),
    )
    return rec


def summary():
    return {
        "mode": "prototype",
        "static_limit_a": STATIC_LIMIT_A,
        "trip_limit_a": TRIP_LIMIT_A,
        "dynamic_min_a": DLR_MIN_A,
        "dynamic_max_a": DLR_MAX_A,
        "temp_max_c": TEMP_MAX_C,
        "temp_warn_c": TEMP_WARN_C,
        "temp_prealarm_c": TEMP_PREALARM_C,
        "sag_warn_m": SAG_WARN_M,
        "sag_crit_m": SAG_CRIT_M,
        "clearance_warn_m": CLEARANCE_WARN_M,
        "clearance_crit_m": CLEARANCE_CRIT_M,
        "current_warn_a": CURRENT_WARN_A,
    }
