"""Open-Meteo hourly wind on a fixed northwest India grid, one request per model."""

import json
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from time import monotonic
from urllib.parse import urlencode

from ..config import require_utc_hour
from .provider_http import ProviderError, get_bytes

GRID_LATS = tuple(range(26, 35))
GRID_LONS = tuple(range(72, 81))
# Latitude-major: all longitudes for 26N, then 27N, and so on.
GRID_NODES = tuple((lat, lon) for lat in GRID_LATS for lon in GRID_LONS)
HISTORY_HOURS = 48

_PROVIDER = "open_meteo"
_LIVE_HOST = "api.open-meteo.com"
_HISTORY_HOST = "historical-forecast-api.open-meteo.com"
_ERA5_HOST = "archive-api.open-meteo.com"
_LEVELS = ("10m", "100m")
_MIXING = "boundary_layer_height"
_MAX_OFFSET_DEG = 0.25
_MIN_MODELS = 2
_GRID_SECONDS = 60
_ENSEMBLE_SECONDS = 180
BLOCK_DAYS = 14
# A real 12-day ERA5 block took 45 s, so a block gets longer than a single window.
_BLOCK_SECONDS = 180


@dataclass(frozen=True)
class WindModel:
    key: str
    api_name: str
    host: str
    path: str
    has_mixing_height: bool


LIVE_MODELS = (
    WindModel("gfs", "gfs_seamless", _LIVE_HOST, "/v1/forecast", True),
    WindModel("icon", "icon_seamless", _LIVE_HOST, "/v1/forecast", False),
    WindModel("ecmwf", "ecmwf_ifs", _LIVE_HOST, "/v1/forecast", True),
)
HISTORICAL_MODELS = (
    WindModel("era5", "era5", _ERA5_HOST, "/v1/archive", True),
    WindModel("gfs", "gfs_seamless", _HISTORY_HOST, "/v1/forecast", True),
    WindModel("icon", "icon_seamless", _HISTORY_HOST, "/v1/forecast", False),
)


@dataclass(frozen=True)
class WindGrid:
    """Arrays are [hour][node]. u is eastward and v northward motion of the air, m/s."""

    model: str
    hours: tuple
    u10: tuple
    v10: tuple
    u100: tuple
    v100: tuple
    mixing_height_m: tuple | None
    max_offset_deg: float


@dataclass(frozen=True)
class WindEnsemble:
    target_at: datetime
    grids: dict
    failures: dict


def _window(target_at):
    return tuple(target_at - timedelta(hours=back) for back in range(HISTORY_HOURS, -1, -1))


def _variables(model):
    names = [f"wind_{kind}_{level}" for level in _LEVELS for kind in ("speed", "direction")]
    if model.has_mixing_height:
        names.append(_MIXING)
    return names


def _request_path(model, target_at):
    hours = _window(target_at)
    return _dated_path(model, hours[0].date(), hours[-1].date())


def _dated_path(model, first_day, last_day):
    query = urlencode({
        "latitude": ",".join(str(lat) for lat, _ in GRID_NODES),
        "longitude": ",".join(str(lon) for _, lon in GRID_NODES),
        "hourly": ",".join(_variables(model)),
        "models": model.api_name,
        "wind_speed_unit": "ms",
        "timezone": "GMT",
        "start_date": first_day.isoformat(),
        "end_date": last_day.isoformat(),
    })
    return f"{model.path}?{query}"


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError
    return float(value)


def _magnitude(value):
    number = _number(value)
    if number < 0:
        raise ValueError
    return number


def _motion(speed, from_deg):
    """Meteorological 'from' direction to (east, north) components of motion."""
    speed, from_deg = _magnitude(speed), _number(from_deg)
    if not 0 <= from_deg <= 360:
        raise ValueError
    angle = math.radians(from_deg)
    return -speed * math.sin(angle), -speed * math.cos(angle)


def _read_node(entry, node, model, slots):
    """Return (coordinate offset, one series per output field) for one location."""
    if type(entry["utc_offset_seconds"]) is not int or entry["utc_offset_seconds"] != 0:
        raise ValueError
    units, hourly = entry["hourly_units"], entry["hourly"]
    expected = {"time": "iso8601"}
    for name in _variables(model):
        expected[name] = "m" if name == _MIXING else "°" if "direction" in name else "m/s"
    if any(units[name] != unit for name, unit in expected.items()):
        raise ValueError
    times = hourly["time"]
    if not isinstance(times, list):
        raise ValueError
    for name in expected:
        if not isinstance(hourly[name], list) or len(hourly[name]) != len(times):
            raise ValueError
    positions = {}
    for index, slot in enumerate(times):
        if slot in positions:
            positions[slot] = None  # duplicated
        else:
            positions[slot] = index
    indexes = [positions.get(slot) for slot in slots]
    if None in indexes:
        raise ValueError
    offset = max(abs(_number(entry[key]) - wanted) for key, wanted in zip(("latitude", "longitude"), node))
    if offset > _MAX_OFFSET_DEG:
        raise ValueError
    series = []
    for level in _LEVELS:
        speeds, directions = hourly[f"wind_speed_{level}"], hourly[f"wind_direction_{level}"]
        series.extend(zip(*(_motion(speeds[i], directions[i]) for i in indexes)))
    if model.has_mixing_height:
        series.append(tuple(_magnitude(hourly[_MIXING][i]) for i in indexes))
    return offset, series


def parse_grid(body, model, target_at):
    require_utc_hour(target_at)
    hours = _window(target_at)
    slots = [hour.strftime("%Y-%m-%dT%H:%M") for hour in hours]
    try:
        payload = json.loads(body)
        if not isinstance(payload, list) or len(payload) != len(GRID_NODES):
            raise ValueError
        offsets, nodes = zip(*(
            _read_node(entry, node, model, slots) for entry, node in zip(payload, GRID_NODES)
        ))
        # Turn [node][field][hour] into one [hour][node] table per field.
        fields = [tuple(zip(*series)) for series in zip(*nodes)]
        mixing = fields[4] if model.has_mixing_height else None
        return WindGrid(model.key, hours, *fields[:4], mixing, max(offsets))
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        pass
    raise ProviderError(_PROVIDER, "invalid_wind_grid")


def fetch_grid(model, target_at, *, deadline=None):
    require_utc_hour(target_at)
    path = _request_path(model, target_at)
    if deadline is None:
        deadline = monotonic() + _GRID_SECONDS
    body = get_bytes(_PROVIDER, model.host, path, deadline=deadline, compressed=True)
    return parse_grid(body, model, target_at)


def fetch_ensemble(models, target_at, *, deadline=None):
    require_utc_hour(target_at)
    if deadline is None:
        deadline = monotonic() + _ENSEMBLE_SECONDS
    grids, failures = {}, {}
    for position, model in enumerate(models):
        # An equal share of what is left, so unused time passes to later models.
        now = monotonic()
        share = now + (deadline - now) / (len(models) - position)
        try:
            grids[model.key] = fetch_grid(model, target_at, deadline=share)
        except ProviderError as error:
            failures[model.key] = error.code
    if len(grids) < _MIN_MODELS:
        raise ProviderError(_PROVIDER, "too_few_models")
    return WindEnsemble(target_at, grids, failures)


def fetch_block(model, first_target, last_target, *, deadline=None):
    """One response body covering the windows of all targets first_target..last_target.

    parse_grid reads any of those targets from it.
    """
    require_utc_hour(first_target)
    require_utc_hour(last_target)
    first_day, last_day = _window(first_target)[0].date(), last_target.date()
    if last_target < first_target or (last_day - first_day).days + 1 > BLOCK_DAYS:
        raise ValueError("A wind block holds at most 14 whole days")
    if deadline is None:
        deadline = monotonic() + _BLOCK_SECONDS
    path = _dated_path(model, first_day, last_day)
    return get_bytes(_PROVIDER, model.host, path, deadline=deadline, compressed=True)


def parse_ensemble(models, target_at, responses):
    """Like fetch_ensemble, from bodies already fetched.

    responses maps a model key to its body, or to the error code of its failed request.
    """
    require_utc_hour(target_at)
    grids, failures = {}, {}
    for model in models:
        response = responses[model.key]
        if isinstance(response, str):
            failures[model.key] = response
            continue
        try:
            grids[model.key] = parse_grid(response, model, target_at)
        except ProviderError as error:
            failures[model.key] = error.code
    if len(grids) < _MIN_MODELS:
        raise ProviderError(_PROVIDER, "too_few_models")
    return WindEnsemble(target_at, grids, failures)
