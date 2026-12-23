"""Build backend/app/data/districts.json from geoBoundaries ADM2 GeoJSON files.

python -m scripts.build_districts IND.geojson PAK.geojson backend/app/data/districts.json
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from backend.app.config import LIVE_BBOX

_COMMIT = "8ce2700661a28ee944350e2b329bbabb58d2ff83"
_SOURCES = (
    {
        "country": "IND", "boundary_id": "IND-ADM2-76128533", "year": 2021,
        "source": "Pathways Data Pvt. Ltd., lgdirectory.gov.in", "licence": "ODbL 1.0",
    },
    {
        "country": "PAK", "boundary_id": "PAK-ADM2-60131773", "year": 2019,
        "source": "geoBoundaries, Wikipedia", "licence": "Public Domain",
    },
)
_PRECISION = 5
_EXCLUDED = {"DATA NOT AVAILABLE"}
_DELHI_PARTS = {
    "Central", "East", "New Delhi", "North", "North East", "North West", "Shahdara", "South",
    "South East", "South West", "West",
}
_DELHI_BOX = (76.8, 28.3, 77.4, 28.95)  # west, south, east, north


def _clean_ring(ring):
    """Rounded ring without the repeated closing point, or None when it encloses nothing."""
    points = []
    for lon, lat, *_ in ring:
        point = [round(lon, _PRECISION), round(lat, _PRECISION)]
        if not points or point != points[-1]:
            points.append(point)
    while len(points) > 1 and points[0] == points[-1]:
        points.pop()
    if len(points) < 3:
        return None
    twice_area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))
    return points if abs(twice_area) > 1e-9 else None


def _clean_polygons(geometry):
    kind, coordinates = geometry["type"], geometry["coordinates"]
    if kind not in ("Polygon", "MultiPolygon"):
        raise ValueError(f"Unexpected geometry type: {kind}")
    polygons = []
    for rings in coordinates if kind == "MultiPolygon" else [coordinates]:
        outer = _clean_ring(rings[0])
        if outer:
            holes = (_clean_ring(ring) for ring in rings[1:])
            polygons.append([outer, *(hole for hole in holes if hole)])
    return polygons


def _bounds(polygons):
    lons, lats = zip(*(point for rings in polygons for point in rings[0]))
    return min(lons), min(lats), max(lons), max(lats)


def _touches(bounds, box):
    return (bounds[0] <= box[2] and bounds[2] >= box[0]
            and bounds[1] <= box[3] and bounds[3] >= box[1])


def _within(bounds, box):
    return (bounds[0] >= box[0] and bounds[1] >= box[1]
            and bounds[2] <= box[2] and bounds[3] <= box[3])


def country_districts(collection, country):
    """Districts whose bounding box touches LIVE_BBOX, sorted by name."""
    named, delhi = [], []
    for feature in collection["features"]:
        name = feature["properties"]["shapeName"].strip()
        if name in _EXCLUDED:
            continue
        polygons = _clean_polygons(feature["geometry"])
        if not polygons:
            continue
        bounds = _bounds(polygons)
        if not _touches(bounds, LIVE_BBOX):
            continue
        if country == "IND" and name in _DELHI_PARTS and _within(bounds, _DELHI_BOX):
            delhi.extend(polygons)
        else:
            named.append((name, polygons))
    if delhi:
        named.append(("Delhi", sorted(delhi)))
    repeated = sorted(name for name, count in Counter(n for n, _ in named).items() if count > 1)
    if repeated:
        raise ValueError(f"Different districts share a name in {country}: {', '.join(repeated)}")
    return [{"country": country, "name": name, "polygons": p} for name, p in sorted(named)]


def build(india, pakistan, output):
    districts = []
    for path, source in zip((india, pakistan), _SOURCES):
        collection = json.loads(Path(path).read_text(encoding="utf-8"))
        districts.extend(country_districts(collection, source["country"]))
    document = {
        "metadata": {
            "provider": "geoBoundaries gbOpen ADM2, simplified",
            "repository": "https://github.com/wmgeolab/geoBoundaries",
            "commit": _COMMIT,
            "sources": list(_SOURCES),
        },
        "districts": districts,
    }
    text = json.dumps(document, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    Path(output).write_bytes((text + "\n").encode())
    return document


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("india")
    parser.add_argument("pakistan")
    parser.add_argument("output")
    args = parser.parse_args(argv)
    document = build(args.india, args.pakistan, args.output)
    counts = Counter(d["country"] for d in document["districts"])
    print(f"Wrote {len(document['districts'])} districts: {dict(counts)}")


if __name__ == "__main__":
    main()
