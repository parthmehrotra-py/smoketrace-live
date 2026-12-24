import json
import math
import random
from datetime import date, datetime, timedelta, timezone

import pytest

from backend.app.config import LIVE_BBOX
from backend.app.models import heat_sources
from backend.app.models.plume import EARTH_R_KM, haversine_km
from backend.app.services import firms_client, provider_http
from backend.app.snapshot_v2 import canonical
from scripts import build_heat_sources

HEADER = "latitude,longitude,acq_date,acq_time,frp,satellite,instrument,confidence\n"
FIRST = date(2026, 10, 1)
SITE = (30.0, 76.0)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Offline test attempted an actual network connection")

    monkeypatch.setattr(provider_http, "HTTPSConnection", unexpected)


def north(km):
    return SITE[0] + math.degrees(km / EARTH_R_KM), SITE[1]


def fire(day, place=SITE):
    when = datetime(2026, 10, 1, 7, tzinfo=timezone.utc) + timedelta(days=day)
    return {"lat": place[0], "lon": place[1], "acquired_at": when.isoformat()}


def catalogue(*points):
    return heat_sources.Catalogue(FIRST, date(2026, 11, 30), "VIIRS_NOAA20_NRT", 100, points)


@pytest.mark.parametrize(("days", "source"), [
    ((0, 1, 2, 3, 21), True),
    ((0, 1, 2, 21), False),
    ((0, 1, 2, 3, 20), False),
    ((0, 0, 0, 0, 0), False),
    ((0, 0, 0, 21, 21), False),
])
def test_dates_and_span_of_a_source_point(days, source):
    assert heat_sources.source_points([fire(d) for d in days]) == ([list(SITE)] if source else [])


@pytest.mark.parametrize(("km", "inside"), [(0.399, True), (0.401, False)])
def test_radius_applies_to_both_parts_of_the_rule(km, inside):
    fires = [fire(d) for d in (0, 1, 2, 3)] + [fire(21, north(km))]
    assert haversine_km(*SITE, *north(km)) == pytest.approx(km)
    assert (list(SITE) in heat_sources.source_points(fires)) is inside
    assert bool(catalogue(SITE).split([fire(0, north(km))])[1]) is inside


def test_the_radius_itself_is_inside(monkeypatch):
    other = north(0.4)
    monkeypatch.setattr(heat_sources, "RADIUS_KM", haversine_km(*SITE, *other))
    assert list(heat_sources.Near([SITE]).within(*other)) == [0]


def test_index_matches_brute_force():
    random.seed(1)
    west, south, east, top = LIVE_BBOX
    centres = [(random.uniform(south, top), random.uniform(west, east)) for _ in range(40)]
    centres += [(top, west), (top, east), (south, west)]
    points = [
        (lat + random.uniform(-0.006, 0.006), lon + random.uniform(-0.007, 0.007))
        for lat, lon in centres for _ in range(30)
    ]
    near = heat_sources.Near(points)
    found = 0
    for lat, lon in points:
        expected = {n for n, p in enumerate(points)
                    if haversine_km(lat, lon, *p) <= heat_sources.RADIUS_KM}
        assert set(near.within(lat, lon)) == expected
        found += len(expected) - 1
    assert found > 1000


def test_applies_from_the_first_utc_date():
    applies = catalogue().applies
    start = datetime(2026, 10, 1, tzinfo=timezone.utc)
    assert not applies(start - timedelta(hours=1))
    assert applies(start) and applies(start + timedelta(days=400))


def test_split_keeps_input_order():
    far = north(5)
    fires = [fire(0, far), fire(1), fire(2, north(9)), fire(3, north(0.1))]
    assert catalogue(SITE).split(fires) == ([fires[0], fires[2]], [fires[1], fires[3]])


def content(**changes):
    data = {
        "schema_version": 1, "rule": dict(heat_sources.RULE), "period_start": "2026-10-01",
        "period_end": "2026-11-30", "product": "VIIRS_NOAA20_NRT", "reference_count": 9,
        "points": [[30.0, 76.0], [30.0, 76.1]],
    }
    return canonical({**data, **changes})


def test_a_well_formed_catalogue_loads():
    assert heat_sources.parse(content()).points == ((30.0, 76.0), (30.0, 76.1))


@pytest.mark.parametrize("body", [
    b"", b"[]", b"null", content(extra=1), content(schema_version=2), content(schema_version=1.0),
    content(rule={**heat_sources.RULE, "min_dates": 4}), content(product="VIIRS_SNPP_SP"),
    content(period_start="20261001"), content(period_end="2026-09-30"), content(period_end=5),
    content(reference_count=1), content(reference_count=9.0), content(points={}),
    content(points=[[30.0]]), content(points=[[30.0, "76"]]), content(points=[[30.0, True]]),
    content(points=[[34.0, 76.0]]), content(points=[[30.0, 80.0]]),
    content(points=[[30.0, 76.1], [30.0, 76.0]]), content(points=[[30.0, 76.0]] * 2),
])
def test_a_malformed_catalogue_is_rejected(body):
    with pytest.raises(ValueError, match="Invalid heat source catalogue"):
        heat_sources.parse(body)


def test_the_committed_catalogue_is_canonical():
    body = heat_sources.DATA_FILE.read_bytes()
    assert body == canonical(json.loads(body)) + b"\n"
    loaded = heat_sources.load()
    assert loaded is heat_sources.load()
    assert (loaded.period_start, loaded.period_end) == (FIRST, date(2026, 11, 30))
    assert (loaded.product, loaded.reference_count) == ("VIIRS_NOAA20_NRT", 14243)
    assert len(loaded.points) == 409


def row(day, lat="30.0", frp="10"):
    return f"{lat},76.0,{day},0700,{frp},N20,VIIRS,n\n"


def build(tmp_path, *extra):
    output = tmp_path / "out.json"
    code = build_heat_sources.main([
        "2026-10-01", "2026-10-22", "--product", "VIIRS_NOAA20_NRT",
        "--output", str(output), *extra,
    ])
    return code, json.loads(output.read_bytes())


def saved(folder, name, *rows):
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(HEADER + "".join(rows))


def test_saved_files_are_filtered_by_product_and_period_without_double_counting(tmp_path, capsys):
    folder = tmp_path / "csv"
    days = [f"2026-10-{d:02d}" for d in (1, 2, 3, 4)]
    saved(folder, "VIIRS_NOAA20_NRT_2026-10-01_5.csv", *map(row, days))
    saved(folder, "VIIRS_NOAA20_NRT_2026-10-04_5.csv", row(days[-1]), row("2026-10-22"))
    # Outside the period, outside the region, and another product.
    saved(folder, "VIIRS_NOAA20_NRT_2026-09-30_2.csv", row("2026-09-30"), row("2026-10-23"),
          row("2026-10-05", lat="40.0"))
    saved(folder, "VIIRS_NOAA20_SP_2026-10-01_5.csv", row("2026-10-05"))
    code, data = build(tmp_path, "--from-csv", str(folder))
    assert code == 0 and data["reference_count"] == 5 and data["points"] == [[30.0, 76.0]]
    assert "5 detections, 1 source points, 5 repeated" in capsys.readouterr().out
    assert (tmp_path / "out.json").read_bytes() == canonical(data) + b"\n"


def test_a_missing_folder_is_reported_without_its_path(tmp_path, capsys):
    with pytest.raises(SystemExit):
        build(tmp_path, "--from-csv", str(tmp_path / "private-folder"))
    message = capsys.readouterr().err
    assert "Build failed (FileNotFoundError)" in message and "private-folder" not in message


@pytest.mark.parametrize("rows", [(row("2026-10-01", frp="11"),), ("broken\n",), ()])
def test_bad_saved_files_fail_safely_and_write_nothing(rows, tmp_path, capsys):
    folder = tmp_path / "private-folder"
    saved(folder, "other.csv")
    if rows:
        saved(folder, "VIIRS_NOAA20_NRT_2026-10-01_5.csv", row("2026-10-01"))
        saved(folder, "VIIRS_NOAA20_NRT_2026-10-06_5.csv", *rows)
    with pytest.raises(SystemExit) as error:
        build(tmp_path, "--from-csv", str(folder))
    message = capsys.readouterr().err
    assert error.value.code == 1 and "Build failed" in message and "private-folder" not in message
    assert not (tmp_path / "out.json").exists()


def test_a_fetched_build_uses_the_range_requests(monkeypatch, tmp_path):
    monkeypatch.setenv("FIRMS_MAP_KEY", "generated-test-key")
    paths = []

    def fake(provider, host, path, **kwargs):
        paths.append(path)
        days, first = path.split("/")[-2:]
        last = date.fromisoformat(first) + timedelta(days=int(days) - 1)
        return (HEADER + row(first) + row(last)).encode()

    monkeypatch.setattr(firms_client, "get_bytes", fake)
    code, data = build(tmp_path)
    assert code == 0 and len(paths) == 5 and data["reference_count"] == 10
    assert data["points"] == [[30.0, 76.0]]


def test_a_fetched_build_without_a_key_fails(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("FIRMS_MAP_KEY", raising=False)
    with pytest.raises(SystemExit):
        build(tmp_path)
    assert "missing_key" in capsys.readouterr().err
