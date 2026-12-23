"""Back-trajectories of the air arriving at a target, through an ensemble of plausible winds."""

import math
from dataclasses import dataclass

from ..config import LIVE_TARGET
from ..services.wind_grid import GRID_LATS, GRID_LONS, HISTORY_HOURS

STEP_MINUTES = 15
ROTATIONS_DEG = (-30, 0, 30)
SPEED_FACTORS = (0.7, 1.0, 1.3)
# Wind used is 10 m * (1 - w) + 100 m * w.
LEVEL_WEIGHTS = (0.5, 1.0)
KM_PER_DEG = 111.2

_SOUTH, _NORTH = GRID_LATS[0], GRID_LATS[-1]
_WEST, _EAST = GRID_LONS[0], GRID_LONS[-1]
_COLUMNS = len(GRID_LONS)


@dataclass(frozen=True)
class Path:
    """Index n is n steps before the target. A path ends where it leaves the wind grid."""

    model: str
    level_weight: float
    rotation_deg: float
    speed_factor: float
    lats: tuple
    lons: tuple
    distance_km: tuple
    step_minutes: int = STEP_MINUTES

    @property
    def hours_inside(self):
        return (len(self.lats) - 1) * self.step_minutes / 60


def inside_grid(lat, lon):
    return _SOUTH <= lat <= _NORTH and _WEST <= lon <= _EAST


def interpolate(tables, hour, lat, lon):
    """Bilinear in space and linear in time for each [hour][node] table.

    hour is the fractional index into the grid's hours.
    """
    if not (inside_grid(lat, lon) and 0 <= hour <= len(tables[0]) - 1):
        raise ValueError("Point is outside the wind grid")
    first = min(int(hour), len(tables[0]) - 2)
    row = min(int(lat - _SOUTH), len(GRID_LATS) - 2)
    column = min(int(lon - _WEST), _COLUMNS - 2)
    later, north, east = hour - first, lat - _SOUTH - row, lon - _WEST - column
    node = row * _COLUMNS + column
    corners = (
        (node, (1 - north) * (1 - east)), (node + 1, (1 - north) * east),
        (node + _COLUMNS, north * (1 - east)), (node + _COLUMNS + 1, north * east),
    )
    values = []
    for table in tables:
        before, after = table[first], table[first + 1]
        values.append(sum(
            weight * ((1 - later) * before[i] + later * after[i]) for i, weight in corners
        ))
    return values


def step(grid, hour, lat, lon, dt_hours, level_weight, rotation_deg=0, speed_factor=1.0):
    """One Petterssen step; a negative dt_hours goes back in time.

    Returns (lat, lon, distance_km), or None when the first guess or the result is off the grid.
    """
    angle = math.radians(rotation_deg)
    cos, sin = math.cos(angle), math.sin(angle)
    tables = (grid.u10, grid.v10, grid.u100, grid.v100)

    def wind(at_hour, at_lat, at_lon):
        u10, v10, u100, v100 = interpolate(tables, at_hour, at_lat, at_lon)
        u = ((1 - level_weight) * u10 + level_weight * u100) * speed_factor
        v = ((1 - level_weight) * v10 + level_weight * v100) * speed_factor
        # Positive rotation turns the motion anticlockwise.
        return u * cos - v * sin, u * sin + v * cos

    def move(u, v):
        km_per_ms = 3.6 * dt_hours
        new_lat = lat + v * km_per_ms / KM_PER_DEG
        scale = KM_PER_DEG * math.cos(math.radians((lat + new_lat) / 2))
        return new_lat, lon + u * km_per_ms / scale

    u1, v1 = wind(hour, lat, lon)
    guess = move(u1, v1)
    if not inside_grid(*guess):
        return None
    u2, v2 = wind(hour + dt_hours, *guess)
    u, v = (u1 + u2) / 2, (v1 + v2) / 2
    new_lat, new_lon = move(u, v)
    if not inside_grid(new_lat, new_lon):
        return None
    return new_lat, new_lon, math.hypot(u, v) * 3.6 * abs(dt_hours)


def trace(grid, level_weight, rotation_deg=0, speed_factor=1.0, *, start=LIVE_TARGET,
          step_minutes=STEP_MINUTES):
    """Trace back HISTORY_HOURS from start at the grid's last hour."""
    if not inside_grid(*start):
        raise ValueError("Target is outside the wind grid")
    lat, lon = start
    lats, lons, distances = [lat], [lon], [0.0]
    dt = step_minutes / 60
    last_hour = len(grid.hours) - 1
    for n in range(HISTORY_HOURS * 60 // step_minutes):
        moved = step(
            grid, last_hour - n * step_minutes / 60, lat, lon, -dt,
            level_weight, rotation_deg, speed_factor,
        )
        if moved is None:
            break
        lat, lon, travelled = moved
        lats.append(lat)
        lons.append(lon)
        distances.append(distances[-1] + travelled)
    return Path(
        grid.model, level_weight, rotation_deg, speed_factor,
        tuple(lats), tuple(lons), tuple(distances), step_minutes,
    )


def trace_ensemble(ensemble, *, start=LIVE_TARGET):
    if any(grid.hours[-1] != ensemble.target_at for grid in ensemble.grids.values()):
        raise ValueError("Wind grid does not end at the target time")
    return tuple(
        trace(grid, level, rotation, factor, start=start)
        for grid in ensemble.grids.values()
        for level in LEVEL_WEIGHTS
        for rotation in ROTATIONS_DEG
        for factor in SPEED_FACTORS
    )
