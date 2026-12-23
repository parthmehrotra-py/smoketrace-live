"""
Gaussian plume dispersion model + plausibility scoring.
Simplified but real physics: standard Pasquill-Gifford formulation.
"""
import math

# Pasquill-Gifford sigma coefficients (rural, simplified power-law fit)
# sigma_y = a * x^b ; sigma_z = c * x^d   (x in km, sigma in m)
# Using stability class "D" (neutral, most common daytime default)
PG_COEFFS = {
    "A": dict(a=0.22, b=0.894, c=0.20, d=0.894),
    "B": dict(a=0.16, b=0.894, c=0.12, d=0.894),
    "C": dict(a=0.11, b=0.894, c=0.08, d=0.894),
    "D": dict(a=0.08, b=0.894, c=0.06, d=0.894),
    "E": dict(a=0.06, b=0.894, c=0.03, d=0.894),
    "F": dict(a=0.04, b=0.894, c=0.016, d=0.894),
}

EARTH_R_KM = 6371.0


def haversine_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_R_KM * math.asin(math.sqrt(a))


def bearing_deg(lat1, lon1, lat2, lon2):
    """Bearing from point1 to point2, degrees from north."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def concentration(source_lat, source_lon, Q, wind_speed_ms, wind_dir_deg,
                   target_lat, target_lon, stability="D", H=50.0, z=0.0):
    """
    Ground-level concentration at target point from a point source.
    Q: emission proxy (use FRP, MW, as-is — relative units only).
    wind_dir_deg: direction wind is BLOWING TOWARDS (met convention flipped for convenience).
    Returns concentration in same relative units as Q (0 if downwind alignment fails or u<=0).
    """
    if wind_speed_ms <= 0:
        return 0.0

    dist_km = haversine_km(source_lat, source_lon, target_lat, target_lon)
    if dist_km < 0.01:
        return 0.0

    brg = bearing_deg(source_lat, source_lon, target_lat, target_lon)
    # angle between wind direction and source->target bearing
    angle_diff = abs((brg - wind_dir_deg + 180) % 360 - 180)

    # downwind distance x, crosswind distance y (km -> m for formula)
    x_km = dist_km * math.cos(math.radians(angle_diff))
    y_km = dist_km * math.sin(math.radians(angle_diff))

    if x_km <= 0:
        return 0.0  # target is upwind of source, no plume reaches it

    y_m = y_km * 1000
    coeff = PG_COEFFS.get(stability, PG_COEFFS["D"])
    sigma_y = coeff["a"] * (x_km ** coeff["b"]) * 1000
    sigma_z = coeff["c"] * (x_km ** coeff["d"]) * 1000
    if sigma_y <= 0 or sigma_z <= 0:
        return 0.0

    u = wind_speed_ms
    term1 = Q / (2 * math.pi * u * sigma_y * sigma_z)
    term2 = math.exp(-(y_m ** 2) / (2 * sigma_y ** 2))
    term3 = (math.exp(-((z - H) ** 2) / (2 * sigma_z ** 2)) +
             math.exp(-((z + H) ** 2) / (2 * sigma_z ** 2)))
    return term1 * term2 * term3


def plausibility_score(source, wind, target, target_time, travel_speed_kmh=None):
    """
    source: dict(lat, lon, frp, acq_time_hours)  -- acq_time_hours = hours since epoch/reference
    wind: dict(speed_ms, dir_deg)
    target: dict(lat, lon)
    target_time: hours since same reference as acq_time_hours
    Returns (score 0-1, breakdown dict)
    """
    conc = concentration(
        source["lat"], source["lon"], source["frp"],
        wind["speed_ms"], wind["dir_deg"],
        target["lat"], target["lon"],
    )

    dist_km = haversine_km(source["lat"], source["lon"], target["lat"], target["lon"])
    brg = bearing_deg(source["lat"], source["lon"], target["lat"], target["lon"])
    angle_diff = abs((brg - wind["dir_deg"] + 180) % 360 - 180)
    wind_alignment = max(0.0, math.cos(math.radians(angle_diff)))  # 1 = perfectly aligned

    # time-lag consistency: expected travel time given wind speed vs actual gap
    speed_kmh = travel_speed_kmh or (wind["speed_ms"] * 3.6)
    expected_travel_h = dist_km / speed_kmh if speed_kmh > 0 else 999
    actual_gap_h = target_time - source["acq_time_hours"]
    if actual_gap_h < 0:
        time_score = 0.0
    else:
        time_score = math.exp(-abs(actual_gap_h - expected_travel_h) / 4.0)  # decay, 4h tolerance

    # normalized later relative to the batch's max — raw value here, not a fixed saturation curve
    conc_score = conc

    score = 0.5 * conc_score + 0.3 * wind_alignment + 0.2 * time_score
    score = max(0.0, min(1.0, score))

    return score, {
        "distance_km": round(dist_km, 1),
        "wind_aligned": wind_alignment > 0.5,
        "wind_alignment_score": round(wind_alignment, 2),
        "time_score": round(time_score, 2),
        "concentration_raw": conc,
        "expected_travel_hours": round(expected_travel_h, 1),
        "actual_gap_hours": round(actual_gap_h, 1),
    }
