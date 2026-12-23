import hashlib
import json
from pathlib import Path

import pytest

from backend.app.models import districts
from scripts import build_districts

DATA = Path(districts.__file__).resolve().parents[1] / "data"


def square(west, south, size):
    return [
        [west, south], [west + size, south], [west + size, south + size], [west, south + size],
    ]


@pytest.mark.parametrize(("lat", "lon", "expected"), [
    (30.21, 74.95, ("IND", "Bathinda")),
    (29.58, 74.33, ("IND", "Hanumangarh")),
    (31.55, 74.34, ("PAK", "Lahore")),
    (28.61, 77.21, ("IND", "Delhi")),
    (30.53, 75.88, ("IND", "Sangrur")),
    (0.0, 0.0, None),
    (22.0, 70.0, None),
])
def test_known_points(lat, lon, expected):
    assert districts.locate(lat, lon) == expected


# Detections from November 2024 that fall in a neighbour once vertices are rounded too far.
@pytest.mark.parametrize(("lat", "lon", "expected"), [
    (31.9761, 74.45509, ("PAK", "Gujranwala")),
    (30.2358, 75.66895, ("IND", "Barnala")),
    (31.09127, 74.58691, ("PAK", "Kasur")),
    (29.49266, 75.28778, ("IND", "Sirsa")),
])
def test_detections_close_to_a_boundary(lat, lon, expected):
    assert districts.locate(lat, lon) == expected


def test_holes_overlap_order_and_gaps():
    entries = districts._index([
        {"country": "IND", "name": "Ring", "polygons": [[square(0, 0, 10), square(4, 4, 2)]]},
        {"country": "PAK", "name": "Over", "polygons": [[square(8, 0, 4)], [square(20, 20, 1)]]},
    ])
    assert districts._find(entries, 1, 1) == ("IND", "Ring")
    assert districts._find(entries, 5, 5) is None
    assert districts._find(entries, 1, 9) == ("IND", "Ring")
    assert districts._find(entries, 1, 11) == ("PAK", "Over")
    assert districts._find(entries, 20.5, 20.5) == ("PAK", "Over")
    assert districts._find(entries, 1, 12.001) is None


def test_data_file_is_ordered_unique_and_matches_its_record():
    body = (DATA / "districts.json").read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(body).hexdigest() in (DATA / "DISTRICTS.md").read_text(encoding="utf-8")
    entries = json.loads(body)["districts"]
    keys = [(d["country"], d["name"]) for d in entries]
    assert keys == sorted(keys) and len(keys) == len(set(keys))
    assert all(name == name.strip() and name != "DATA NOT AVAILABLE" for _, name in keys)
    assert not {("IND", "New Delhi"), ("IND", "South West"), ("IND", "Shahdara")} & set(keys)


def feature(name, *rings):
    return {"properties": {"shapeName": name},
            "geometry": {"type": "Polygon", "coordinates": list(rings)}}


def test_build_cleans_merges_and_repeats_byte_for_byte(tmp_path):
    india = [
        feature("Zed ", [[75.000001, 30], [75.000002, 30], [76, 30], [76, 31.234567], [75.000001, 30]],
                square(75.5, 30.2, 0.000001)),
        feature("New Delhi", square(77.1, 28.5, 0.1)),
        feature("Central", square(77.2, 28.6, 0.1)),
        feature("East", square(75, 29, 0.5)),
        feature("DATA NOT AVAILABLE", square(75, 29, 1)),
        feature("Far", square(90, 20, 1)),
        feature("Flat", [[75, 30], [76, 30], [75, 30]]),
    ]
    paths = []
    for name, features in (("ind", india), ("pak", [feature("Aye", square(74, 31, 0.5))])):
        paths.append(tmp_path / f"{name}.geojson")
        paths[-1].write_text(json.dumps({"features": features}), encoding="utf-8")
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    document = build_districts.build(*paths, first)
    build_districts.build(*paths, second)
    assert first.read_bytes() == second.read_bytes()
    assert b"\r" not in first.read_bytes()
    by_name = {(d["country"], d["name"]): d["polygons"] for d in document["districts"]}
    assert list(by_name) == [("IND", "Delhi"), ("IND", "East"), ("IND", "Zed"), ("PAK", "Aye")]
    assert len(by_name["IND", "Delhi"]) == 2
    assert by_name["IND", "Zed"] == [[[[75.0, 30], [76, 30], [76, 31.23457]]]]


def test_build_refuses_to_merge_districts_that_share_a_name():
    collection = {"features": [
        feature("Twin", square(75, 29, 0.5)), feature("Twin ", square(76, 30, 0.5)),
    ]}
    with pytest.raises(ValueError, match="share a name"):
        build_districts.country_districts(collection, "IND")
