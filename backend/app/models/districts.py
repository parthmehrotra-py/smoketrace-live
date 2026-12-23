"""District lookup for grouping detections. See backend/app/data/DISTRICTS.md."""

import json
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).resolve().parents[1] / "data/districts.json"


def _index(districts):
    """One entry per polygon, keeping the order of the districts."""
    entries = []
    for district in districts:
        key = (district["country"], district["name"])
        for rings in district["polygons"]:
            lons, lats = zip(*rings[0])
            entries.append((min(lats), max(lats), min(lons), max(lons), key, rings))
    return tuple(entries)


@lru_cache(maxsize=None)
def _load():
    return _index(json.loads(_DATA.read_bytes())["districts"])


def _inside(rings, lat, lon):
    """Even-odd rule over the outer ring and holes together."""
    inside = False
    for ring in rings:
        x1, y1 = ring[-1]
        for x2, y2 in ring:
            if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
                inside = not inside
            x1, y1 = x2, y2
    return inside


def _find(entries, lat, lon):
    for south, north, west, east, key, rings in entries:
        if south <= lat <= north and west <= lon <= east and _inside(rings, lat, lon):
            return key
    return None


def locate(lat, lon):
    """(country, name) of the district holding the point, or None.

    Where polygons overlap, the first in the data file wins: India before Pakistan, then by
    name. A point in a gap between polygons is not moved to a neighbour.
    """
    return _find(_load(), lat, lon)
