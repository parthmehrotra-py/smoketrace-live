"""Repeated heat sources: places that burn on many days are left out of the ranking.

A reference detection is a source point when the reference detections within RADIUS_KM of it,
itself included, fall on at least MIN_DATES UTC dates spanning at least MIN_SPAN_DAYS days.
A detection within RADIUS_KM of a source point is a repeated heat source.
"""

import json
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from functools import cached_property, lru_cache
from pathlib import Path

from ..config import LIVE_BBOX
from ..services.firms_client import WINDOW_PRODUCTS
from .plume import haversine_km

RADIUS_KM = 0.4
MIN_DATES = 5
MIN_SPAN_DAYS = 21
SCHEMA_VERSION = 1
RULE = {"radius_km": RADIUS_KM, "min_dates": MIN_DATES, "min_span_days": MIN_SPAN_DAYS}
DATA_FILE = Path(__file__).resolve().parents[1] / "data/heat_sources.json"
# Wider than RADIUS_KM in both directions below 40 degrees of latitude, so a neighbour is
# never more than one cell away anywhere in LIVE_BBOX.
_CELL_DEG = 0.005


def _cell(lat, lon):
    return math.floor(lat / _CELL_DEG), math.floor(lon / _CELL_DEG)


class Near:
    """Grid index over (lat, lon) points."""

    def __init__(self, points):
        self.cells = defaultdict(list)
        for n, (lat, lon) in enumerate(points):
            self.cells[_cell(lat, lon)].append((lat, lon, n))

    def within(self, lat, lon):
        """Positions of the points within RADIUS_KM, boundary included."""
        row, column = _cell(lat, lon)
        for r in (row - 1, row, row + 1):
            for c in (column - 1, column, column + 1):
                for other_lat, other_lon, n in self.cells.get((r, c), ()):
                    if haversine_km(lat, lon, other_lat, other_lon) <= RADIUS_KM:
                        yield n


def source_points(fires):
    """Sorted, deduplicated [lat, lon] of the reference detections that are source points."""
    near = Near([(f["lat"], f["lon"]) for f in fires])
    days = [datetime.fromisoformat(f["acquired_at"]).astimezone(timezone.utc).date() for f in fires]
    found = set()
    for fire in fires:
        dates = {days[n] for n in near.within(fire["lat"], fire["lon"])}
        if len(dates) >= MIN_DATES and (max(dates) - min(dates)).days >= MIN_SPAN_DAYS:
            found.add((fire["lat"], fire["lon"]))
    return [list(point) for point in sorted(found)]


@dataclass(frozen=True)
class Catalogue:
    period_start: date
    period_end: date
    product: str
    reference_count: int
    points: tuple  # sorted (lat, lon) pairs

    @cached_property
    def _near(self):
        return Near(self.points)

    def applies(self, target_at):
        return target_at.astimezone(timezone.utc).date() >= self.period_start

    def split(self, fires):
        """(kept fires, repeated fires), each in input order."""
        kept, repeated = [], []
        for fire in fires:
            found = next(self._near.within(fire["lat"], fire["lon"]), None)
            (kept if found is None else repeated).append(fire)
        return kept, repeated


def parse(content):
    """A Catalogue from the file's bytes, or ValueError."""
    try:
        data = json.loads(content)
        if set(data) != {"schema_version", "rule", "period_start", "period_end", "product",
                         "reference_count", "points"}:
            raise ValueError
        if type(data["schema_version"]) is not int or data["schema_version"] != SCHEMA_VERSION:
            raise ValueError
        if data["rule"] != RULE or data["product"] not in WINDOW_PRODUCTS:
            raise ValueError
        first, last = (date.fromisoformat(data[k]) for k in ("period_start", "period_end"))
        if [first.isoformat(), last.isoformat()] != [data["period_start"], data["period_end"]]:
            raise ValueError
        count, points = data["reference_count"], data["points"]
        west, south, east, north = LIVE_BBOX
        if first > last or type(count) is not int or not isinstance(points, list) or count < len(points):
            raise ValueError
        for point in points:
            if not (isinstance(point, list) and len(point) == 2
                    and all(type(v) in (int, float) for v in point)
                    and south <= point[0] <= north and west <= point[1] <= east):
                raise ValueError
        if any(a >= b for a, b in zip(points, points[1:])):
            raise ValueError
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ValueError("Invalid heat source catalogue") from None
    return Catalogue(first, last, data["product"], count, tuple(map(tuple, points)))


@lru_cache(maxsize=None)
def load():
    return parse(DATA_FILE.read_bytes())
