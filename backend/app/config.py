from datetime import datetime, timezone

# Legacy model inputs express elapsed hours from the bundled ERA5 reference.
REFERENCE_ISO = "2024-11-01T00:00:00Z"
REFERENCE_TIME = datetime.fromisoformat(REFERENCE_ISO)
LIVE_TARGET = (28.6139, 77.2090)
LIVE_BBOX = (73.5, 27, 79, 33)  # west, south, east, north


def require_utc_hour(target_at):
    if (
        target_at.utcoffset() != timezone.utc.utcoffset(None)
        or target_at.minute
        or target_at.second
        or target_at.microsecond
    ):
        raise ValueError("Target time must be a whole UTC hour")
