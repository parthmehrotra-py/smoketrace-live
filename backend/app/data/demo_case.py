"""
Synthetic detections and fixed wind for the explicit offline Replay.
Time reference: hours since 2024-11-01T00:00:00Z (t=0) — matches bundled era5_wind.nc and config.REFERENCE_ISO.
"""

TARGET_SPIKE = {
    "lat": 28.6139,   # Delhi (ITO/central)
    "lon": 77.2090,
    "time_hours": 81.0,  # 2024-11-04 09:00 UTC
}

WIND_FIELD = {
    "speed_ms": 3.2,
    "dir_deg": 135.0,
}

FIRE_EVENTS = [
    {"id": "F1", "lat": 30.10, "lon": 75.65, "frp": 85.0, "acq_time_hours": 68.0, "confidence": 88},
    {"id": "F2", "lat": 29.85, "lon": 76.40, "frp": 60.0, "acq_time_hours": 72.0, "confidence": 75},
    {"id": "F3", "lat": 29.40, "lon": 76.95, "frp": 40.0, "acq_time_hours": 75.0, "confidence": 70},
    {"id": "F4", "lat": 30.90, "lon": 75.85, "frp": 95.0, "acq_time_hours": 64.0, "confidence": 90},
    {"id": "F5", "lat": 28.95, "lon": 78.10, "frp": 55.0, "acq_time_hours": 74.0, "confidence": 65},
    {"id": "F6", "lat": 27.90, "lon": 77.00, "frp": 30.0, "acq_time_hours": 77.0, "confidence": 55},
]
