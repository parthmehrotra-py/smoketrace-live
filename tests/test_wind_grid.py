import gzip
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from backend.app.services import provider_http, wind_grid
from backend.app.services.provider_http import ProviderError

FIXTURES = Path(__file__).parent / "fixtures" / "wind_grid"
RECORDED_AT = datetime(2024, 11, 13, 9, tzinfo=timezone.utc)
TARGET_AT = datetime(2026, 12, 12, tzinfo=timezone.utc)
NODES = [(lat, lon) for lat in range(26, 35) for lon in range(72, 81)]
LIVE = {model.key: model for model in wind_grid.LIVE_MODELS}
HISTORICAL = {model.key: model for model in wind_grid.HISTORICAL_MODELS}
GFS, ICON = HISTORICAL["gfs"], HISTORICAL["icon"]
SPEEDS = ("wind_speed_10m", "wind_speed_100m")
DIRECTIONS = ("wind_direction_10m", "wind_direction_100m")
# Synthetic bodies cover three whole days: hour 24 is the first needed hour, 72 the last.
FIRST, LAST = 0, 48


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Offline test attempted an actual network connection")

    monkeypatch.setattr(provider_http, "HTTPSConnection", unexpected)


def make_payload():
    """One hour before the window, the 49 needed hours, and one hour after."""
    start = TARGET_AT - timedelta(hours=49)
    times = [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(51)]
    payload = []
    for lat, lon in NODES:
        hourly = {"time": list(times)}
        units = {"time": "iso8601", "boundary_layer_height": "m"}
        for name in SPEEDS:
            hourly[name], units[name] = [3.0] * 51, "m/s"
        for name in DIRECTIONS:
            hourly[name], units[name] = [90] * 51, "°"
        hourly["boundary_layer_height"] = [500.0] * 51
        payload.append({
            "latitude": lat, "longitude": lon, "utc_offset_seconds": 0,
            "hourly_units": units, "hourly": hourly,
        })
    return payload


def parse(payload, model=GFS):
    return wind_grid.parse_grid(json.dumps(payload).encode(), model, TARGET_AT)


def assert_rejected(body, model=GFS, target_at=TARGET_AT):
    with pytest.raises(ProviderError) as error:
        wind_grid.parse_grid(body, model, target_at)
    assert str(error.value) == "open_meteo: invalid_wind_grid"
    assert (error.value.provider, error.value.code) == ("open_meteo", "invalid_wind_grid")
    assert error.value.__cause__ is None and error.value.__context__ is None


def test_grid_and_model_constants():
    assert wind_grid.GRID_LATS == tuple(range(26, 35))
    assert wind_grid.GRID_LONS == tuple(range(72, 81))
    assert wind_grid.HISTORY_HOURS == 48
    assert [m.key for m in wind_grid.LIVE_MODELS] == ["gfs", "icon", "ecmwf"]
    assert [m.key for m in wind_grid.HISTORICAL_MODELS] == ["era5", "gfs", "icon"]


@pytest.mark.parametrize(("key", "model"), [
    ("era5", HISTORICAL["era5"]), ("gfs", GFS), ("icon", ICON), ("ecmwf", LIVE["ecmwf"]),
])
def test_recorded_response_matches_an_independent_reading(key, model):
    body = gzip.decompress((FIXTURES / f"{key}.json.gz").read_bytes())
    raw = json.loads(body)
    grid = wind_grid.parse_grid(body, model, RECORDED_AT)

    assert grid.model == key
    assert len(grid.hours) == 49
    assert grid.hours[0] == datetime(2024, 11, 11, 9, tzinfo=timezone.utc)
    assert grid.hours[-1] == RECORDED_AT
    assert all(b - a == timedelta(hours=1) for a, b in zip(grid.hours, grid.hours[1:]))
    for table in (grid.u10, grid.v10, grid.u100, grid.v100):
        assert len(table) == 49 and all(len(row) == 81 for row in table)

    for hour, node in ((0, 0), (0, 80), (17, 13), (24, 40), (48, 0), (48, 80)):
        hourly = raw[node]["hourly"]
        index = hourly["time"].index(grid.hours[hour].strftime("%Y-%m-%dT%H:%M"))
        for level, u, v in (("10m", grid.u10, grid.v10), ("100m", grid.u100, grid.v100)):
            speed = hourly[f"wind_speed_{level}"][index]
            towards = math.radians(hourly[f"wind_direction_{level}"][index] + 180)
            assert u[hour][node] == pytest.approx(speed * math.sin(towards), abs=1e-9)
            assert v[hour][node] == pytest.approx(speed * math.cos(towards), abs=1e-9)
        if key == "icon":
            assert "boundary_layer_height" not in hourly
        else:
            assert grid.mixing_height_m[hour][node] == hourly["boundary_layer_height"][index]

    assert (grid.mixing_height_m is None) == (key == "icon")
    offsets = [
        max(abs(item["latitude"] - lat), abs(item["longitude"] - lon))
        for item, (lat, lon) in zip(raw, NODES)
    ]
    assert grid.max_offset_deg == pytest.approx(max(offsets))


@pytest.mark.parametrize(("from_deg", "u", "v"), [
    (0, 0, -3), (90, -3, 0), (180, 0, 3), (270, 3, 0), (360, 0, -3),
])
def test_components_point_where_the_air_is_going(from_deg, u, v):
    payload = make_payload()
    for entry in payload:
        for name in DIRECTIONS:
            entry["hourly"][name] = [from_deg] * 51
    grid = parse(payload)
    for east, north in ((grid.u10, grid.v10), (grid.u100, grid.v100)):
        assert east[0][0] == pytest.approx(u, abs=1e-9)
        assert north[0][0] == pytest.approx(v, abs=1e-9)


def test_values_land_at_the_right_hour_node_and_level():
    payload = make_payload()
    hourly = payload[9 * 2 + 5]["hourly"]  # 28N, 77E
    hourly["wind_speed_10m"][1 + 7] = 11.0
    hourly["wind_speed_100m"][1 + 30] = 13.0
    hourly["boundary_layer_height"][1 + 48] = 1234.0
    grid = parse(payload)
    assert grid.u10[7][23] == pytest.approx(-11)
    assert grid.u100[30][23] == pytest.approx(-13)
    assert grid.mixing_height_m[48][23] == 1234
    assert sum(value != pytest.approx(-3) for row in grid.u10 for value in row) == 1
    assert sum(value != pytest.approx(-3) for row in grid.u100 for value in row) == 1
    assert sum(value != 500 for row in grid.mixing_height_m for value in row) == 1


def test_nulls_outside_the_window_are_ignored():
    payload = make_payload()
    for entry in payload:
        for name, values in entry["hourly"].items():
            if name != "time":
                values[0] = values[-1] = None
    assert len(parse(payload).hours) == 49


def test_limits_are_inclusive():
    payload = make_payload()
    payload[0]["latitude"] = 26.25
    payload[1]["longitude"] = 72.75
    for name in SPEEDS:
        payload[0]["hourly"][name] = [0] * 51
    payload[0]["hourly"]["boundary_layer_height"] = [0] * 51
    grid = parse(payload)
    assert grid.max_offset_deg == 0.25
    assert grid.mixing_height_m[0][0] == 0


@pytest.mark.parametrize("extra", [None, [None] * 51, [700.0] * 51])
def test_model_without_mixing_height_never_reports_one(extra):
    payload = make_payload()
    for entry in payload:
        if extra is None:
            del entry["hourly"]["boundary_layer_height"], entry["hourly_units"]["boundary_layer_height"]
        else:
            entry["hourly"]["boundary_layer_height"] = extra
            entry["hourly_units"]["boundary_layer_height"] = "undefined"
    assert parse(payload, ICON).mixing_height_m is None


@pytest.mark.parametrize("body", [
    b"", b"<html>", b"\xff", b"null", b"{}", b'"text"', b"[" * 200_000,
    json.dumps([None] * 81).encode(), json.dumps([[]] * 81).encode(),
])
def test_rejects_bodies_that_are_not_a_location_list(body):
    assert_rejected(body)


@pytest.mark.parametrize("change", [
    lambda p: p.pop(),
    lambda p: p.append(p[-1]),
    lambda p: p.__setitem__(slice(0, 2), [p[1], p[0]]),
    lambda p: p[0].__setitem__("latitude", 26.26),
    lambda p: p[80].__setitem__("longitude", 79.74),
    lambda p: p[3].__setitem__("latitude", None),
    lambda p: p[3].__setitem__("longitude", float("nan")),
    lambda p: p[3].__delitem__("latitude"),
    lambda p: p[5].__setitem__("utc_offset_seconds", 19800),
    lambda p: p[5].__setitem__("utc_offset_seconds", 0.0),
    lambda p: p[5].__setitem__("utc_offset_seconds", False),
    lambda p: p[5].__delitem__("hourly"),
    lambda p: p[80]["hourly_units"].__setitem__("time", "unixtime"),
    lambda p: p[80]["hourly_units"].__setitem__("wind_speed_10m", "km/h"),
    lambda p: p[80]["hourly_units"].__setitem__("wind_speed_100m", "km/h"),
    lambda p: p[80]["hourly_units"].__setitem__("wind_direction_10m", "rad"),
    lambda p: p[80]["hourly_units"].__setitem__("wind_direction_100m", "rad"),
    lambda p: p[80]["hourly_units"].__setitem__("boundary_layer_height", "ft"),
    lambda p: p[80]["hourly_units"].__delitem__("boundary_layer_height"),
    lambda p: p[80]["hourly"].__delitem__("boundary_layer_height"),
    lambda p: p[80]["hourly"].__delitem__("wind_speed_100m"),
    lambda p: p[9]["hourly"].__setitem__("time", None),
    lambda p: p[9]["hourly"]["time"].__setitem__(1 + FIRST, "2026-01-01T00:00"),
    lambda p: p[9]["hourly"]["time"].__setitem__(1 + LAST, "2026-01-01T00:00"),
    lambda p: p[9]["hourly"]["time"].__setitem__(0, p[9]["hourly"]["time"][20]),
    lambda p: p[9]["hourly"]["wind_speed_10m"].pop(),
    lambda p: p[9]["hourly"]["wind_direction_100m"].append(90),
    lambda p: p[9]["hourly"]["boundary_layer_height"].pop(),
    lambda p: p[9]["hourly"].__setitem__("wind_speed_10m", "3" * 51),
])
def test_rejects_wrong_shape_grid_units_or_hours(change):
    payload = make_payload()
    change(payload)
    assert_rejected(json.dumps(payload).encode())


BAD_VALUES = [None, True, False, "3", float("nan"), float("inf"), 10 ** 400]


@pytest.mark.parametrize(("name", "value"), [
    (name, value)
    for names, extra in ((SPEEDS, [-0.1]), (DIRECTIONS, [-1, 361]),
                         (("boundary_layer_height",), [-1]))
    for name in names
    for value in BAD_VALUES + extra
])
def test_rejects_bad_needed_values(name, value):
    for hour in (FIRST, LAST):
        payload = make_payload()
        payload[40]["hourly"][name][1 + hour] = value
        assert_rejected(json.dumps(payload).encode())


@pytest.mark.parametrize(("models", "key", "host", "path", "api_name", "mixing"), [
    (LIVE, "gfs", "api.open-meteo.com", "/v1/forecast", "gfs_seamless", True),
    (LIVE, "icon", "api.open-meteo.com", "/v1/forecast", "icon_seamless", False),
    (LIVE, "ecmwf", "api.open-meteo.com", "/v1/forecast", "ecmwf_ifs", True),
    (HISTORICAL, "era5", "archive-api.open-meteo.com", "/v1/archive", "era5", True),
    (HISTORICAL, "gfs", "historical-forecast-api.open-meteo.com", "/v1/forecast", "gfs_seamless", True),
    (HISTORICAL, "icon", "historical-forecast-api.open-meteo.com", "/v1/forecast", "icon_seamless", False),
])
def test_request_host_and_exact_query(models, key, host, path, api_name, mixing, monkeypatch):
    calls = []

    def fake_get(provider, request_host, request_path, *, deadline, compressed):
        assert compressed is True
        calls.append((provider, request_host, urlsplit(request_path), deadline))
        return json.dumps(make_payload()).encode()

    monkeypatch.setattr(wind_grid, "get_bytes", fake_get)
    grid = wind_grid.fetch_grid(models[key], TARGET_AT, deadline=123.0)
    (provider, request_host, url, deadline), = calls
    assert (provider, request_host, url.path, deadline) == ("open_meteo", host, path, 123.0)
    hourly = "wind_speed_10m,wind_direction_10m,wind_speed_100m,wind_direction_100m"
    assert parse_qs(url.query) == {
        "latitude": [",".join(str(lat) for lat, _ in NODES)],
        "longitude": [",".join(str(lon) for _, lon in NODES)],
        "hourly": [hourly + (",boundary_layer_height" if mixing else "")],
        "models": [api_name],
        "wind_speed_unit": ["ms"],
        "timezone": ["GMT"],
        # Midnight target: the window reaches back exactly two dates.
        "start_date": ["2026-12-10"],
        "end_date": ["2026-12-12"],
    }
    assert (grid.mixing_height_m is None) != mixing


def test_direct_fetch_asks_for_compression_with_sixty_seconds(monkeypatch):
    seen = {}

    def fake_get(provider, host, path, **kwargs):
        seen.update(kwargs)
        return json.dumps(make_payload()).encode()

    monkeypatch.setattr(wind_grid, "monotonic", lambda: 500.0)
    monkeypatch.setattr(wind_grid, "get_bytes", fake_get)
    wind_grid.fetch_grid(GFS, TARGET_AT)
    assert seen == {"deadline": 560.0, "compressed": True}


def test_rejects_times_that_are_not_whole_utc_hours():
    for bad in (TARGET_AT.replace(tzinfo=None), TARGET_AT.replace(minute=1)):
        with pytest.raises(ValueError, match="whole UTC hour"):
            wind_grid.fetch_grid(GFS, bad)
        with pytest.raises(ValueError, match="whole UTC hour"):
            wind_grid.parse_grid(b"[]", GFS, bad)
        with pytest.raises(ValueError, match="whole UTC hour"):
            wind_grid.fetch_ensemble(wind_grid.LIVE_MODELS, bad)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def fake_fetch(monkeypatch, behaviour, clock=None):
    """behaviour maps model key to (seconds taken or None for all of it, error code or None)."""
    clock = clock or Clock()
    calls = []

    def fetch(model, target_at, *, deadline):
        calls.append((model.key, target_at, deadline - clock.now))
        seconds, code = behaviour[model.key]
        clock.now = deadline if seconds is None else clock.now + seconds
        if code:
            raise ProviderError("open_meteo", code)
        return f"grid-{model.key}"

    monkeypatch.setattr(wind_grid, "monotonic", clock)
    monkeypatch.setattr(wind_grid, "fetch_grid", fetch)
    return clock, calls


@pytest.mark.parametrize("failed", ["gfs", "icon", "ecmwf"])
def test_one_failed_model_is_reported_and_the_others_kept(failed, monkeypatch):
    behaviour = {key: (1, "http_503" if key == failed else None) for key in ("gfs", "icon", "ecmwf")}
    _, calls = fake_fetch(monkeypatch, behaviour)
    result = wind_grid.fetch_ensemble(wind_grid.LIVE_MODELS, TARGET_AT)
    kept = [key for key in ("gfs", "icon", "ecmwf") if key != failed]
    assert result.target_at == TARGET_AT
    assert result.grids == {key: f"grid-{key}" for key in kept}
    assert result.failures == {failed: "http_503"}
    assert [call[0] for call in calls] == ["gfs", "icon", "ecmwf"]


@pytest.mark.parametrize("working", [(), ("icon",)])
def test_fewer_than_two_models_is_an_unchained_error(working, monkeypatch):
    behaviour = {key: (1, None if key in working else "network_error") for key in LIVE}
    _, calls = fake_fetch(monkeypatch, behaviour)
    with pytest.raises(ProviderError) as error:
        wind_grid.fetch_ensemble(wind_grid.LIVE_MODELS, TARGET_AT)
    assert str(error.value) == "open_meteo: too_few_models"
    assert error.value.__cause__ is None and error.value.__context__ is None
    assert len(calls) == 3


def test_programming_errors_are_not_recorded_as_model_failures(monkeypatch):
    def broken(*args, **kwargs):
        raise TypeError("bug")

    monkeypatch.setattr(wind_grid, "fetch_grid", broken)
    with pytest.raises(TypeError, match="bug"):
        wind_grid.fetch_ensemble(wind_grid.LIVE_MODELS, TARGET_AT)


def test_slow_models_only_use_their_share_of_one_deadline(monkeypatch):
    behaviour = {key: (None, "deadline_exceeded") for key in LIVE}
    behaviour["ecmwf"] = (None, None)
    behaviour["icon"] = (None, None)
    clock, calls = fake_fetch(monkeypatch, behaviour)
    wind_grid.fetch_ensemble(wind_grid.LIVE_MODELS, TARGET_AT, deadline=clock.now + 60)
    assert [call[2] for call in calls] == pytest.approx([20, 20, 20])
    assert clock.now == pytest.approx(1060)


def test_unused_time_passes_to_later_models(monkeypatch):
    clock, calls = fake_fetch(monkeypatch, {"gfs": (2, None), "icon": (9, None), "ecmwf": (1, None)})
    wind_grid.fetch_ensemble(wind_grid.LIVE_MODELS, TARGET_AT, deadline=clock.now + 60)
    assert [call[2] for call in calls] == pytest.approx([20, 29, 49])
    assert [call[1] for call in calls] == [TARGET_AT] * 3


def test_default_deadline_is_shared_too(monkeypatch):
    _, calls = fake_fetch(monkeypatch, {key: (None, None) for key in LIVE})
    wind_grid.fetch_ensemble(wind_grid.LIVE_MODELS, TARGET_AT)
    assert [call[2] for call in calls] == pytest.approx([60, 60, 60])


def test_transport_failures_stay_sanitized_end_to_end(monkeypatch):
    def refuse(*args):
        raise OSError("request path with latitude=26")

    monkeypatch.setattr(provider_http, "_get_compressed", refuse)
    monkeypatch.setattr(provider_http, "sleep", lambda delay: None)
    with pytest.raises(ProviderError) as error:
        wind_grid.fetch_grid(GFS, TARGET_AT)
    assert str(error.value) == "open_meteo: network_error"
    assert error.value.__context__ is None
