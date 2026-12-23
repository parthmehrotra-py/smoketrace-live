"""Open-Meteo receptor-hour wind, with direction converted once for the model."""

import json
import math
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlencode

from ..config import LIVE_TARGET, require_utc_hour
from .provider_http import ProviderError, get_bytes

_HOST = "api.open-meteo.com"
_PROVIDER = "open_meteo"
_SPEED = "wind_speed_10m"
_DIRECTION = "wind_direction_10m"


@dataclass(frozen=True)
class WindSample:
    valid_at: datetime
    speed_ms: float
    from_deg: float
    towards_deg: float
    grid_lat: float
    grid_lon: float

    def model_wind(self):
        return {"speed_ms": self.speed_ms, "dir_deg": self.towards_deg}


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError
    return float(value)


def fetch_wind(target_at, *, deadline=None):
    require_utc_hour(target_at)
    query = urlencode({
        "latitude": LIVE_TARGET[0],
        "longitude": LIVE_TARGET[1],
        "hourly": f"{_SPEED},{_DIRECTION}",
        "wind_speed_unit": "ms",
        "timezone": "GMT",
        "past_days": 1,
        "forecast_days": 1,
    })
    body = get_bytes(_PROVIDER, _HOST, f"/v1/forecast?{query}", deadline=deadline)
    return parse_wind(body, target_at)


def parse_wind(body, target_at):
    require_utc_hour(target_at)
    try:
        payload = json.loads(body)
        units = payload["hourly_units"]
        if (
            type(payload["utc_offset_seconds"]) is not int
            or payload["utc_offset_seconds"] != 0
            or units["time"] != "iso8601"
            or units[_SPEED] != "m/s"
            or units[_DIRECTION] != "°"
        ):
            raise ValueError
        hourly = payload["hourly"]
        times, speeds, directions = hourly["time"], hourly[_SPEED], hourly[_DIRECTION]
        if not all(isinstance(values, list) for values in (times, speeds, directions)):
            raise ValueError
        slot = target_at.strftime("%Y-%m-%dT%H:%M")
        if len(times) != len(speeds) or len(times) != len(directions) or times.count(slot) != 1:
            raise ValueError
        index = times.index(slot)
        speed, direction = _number(speeds[index]), _number(directions[index])
        lat, lon = _number(payload["latitude"]), _number(payload["longitude"])
        if speed < 0 or not 0 <= direction <= 360 or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError
        return WindSample(target_at, speed, direction, (direction + 180) % 360, lat, lon)
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    raise ProviderError(_PROVIDER, "invalid_wind")
