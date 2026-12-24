import copy
import csv
import gzip
import json
import math
import traceback
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from backend.app import snapshot_v2
from backend.app.config import LIVE_TARGET, REFERENCE_TIME
from backend.app.models import districts, heat_sources, ranking, trajectory
from backend.app.models.plume import haversine_km
from backend.app.services import firms_client, provider_http, wind_grid
from backend.app.services.provider_http import ProviderError
from scripts import build_v2

FIXTURES = Path(__file__).parent / "fixtures"
TARGET = datetime(2024, 11, 13, 9, tzinfo=timezone.utc)
NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)
SHA = "a" * 40
HEADER = "latitude,longitude,acq_date,acq_time,frp,satellite,instrument,confidence\n"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Offline test attempted an actual network connection")

    monkeypatch.setattr(provider_http, "HTTPSConnection", unexpected)
    monkeypatch.setattr(build_v2, "_now", lambda: NOW)
    monkeypatch.setattr(build_v2, "_code_sha", lambda: SHA)
    monkeypatch.setattr(build_v2, "sleep", lambda seconds: None)


def use_catalogue(monkeypatch, *points, start=date(2026, 10, 1)):
    catalogue = heat_sources.Catalogue(
        start, date(2026, 11, 30), "VIIRS_NOAA20_NRT", 100, tuple(sorted(set(points))),
    )
    monkeypatch.setattr(heat_sources, "load", lambda: catalogue)


@pytest.fixture(autouse=True)
def no_heat_sources(monkeypatch):
    # The made-up fires here must not depend on where the committed catalogue has sources.
    use_catalogue(monkeypatch)


@pytest.fixture(scope="module")
def recorded(tmp_path_factory):
    """The regression inputs gathered in one --fixture directory."""
    folder = tmp_path_factory.mktemp("recorded")
    for name in ("fires.csv", "fixture.json"):
        (folder / name).write_bytes((FIXTURES / "snapshot_v2" / name).read_bytes())
    for key in ("era5", "gfs", "icon"):
        (folder / f"{key}.json.gz").write_bytes((FIXTURES / f"wind_grid/{key}.json.gz").read_bytes())
    return folder


@pytest.fixture(scope="module")
def regression(recorded):
    inputs = build_v2.Offline(recorded)
    batch = inputs.fires(TARGET, "archive")
    models = wind_grid.HISTORICAL_MODELS
    ensemble = wind_grid.parse_ensemble(
        models, TARGET, build_v2._responses(inputs, models, TARGET, TARGET),
    )
    data = snapshot_v2.make_snapshot_v2(
        mode="archive", dataset_kind="fixture", code_sha=SHA, generated_at=TARGET,
        ensemble=ensemble, batch=batch,
    )
    return data, ensemble, batch


def test_regression_case(regression):
    data, _, batch = regression
    assert data["status"] == "agree"
    assert data["summary"]["supported"] == 190 and data["summary"]["detections"] == 763
    assert [a["district"] for a in data["areas"][:4]] == ["Muktsar", "Sangrur", "Mansa", "Hanumangarh"]
    assert [len(a["models_agreeing"]) for a in data["areas"][:4]] == [3, 3, 3, 2]
    assert data["firms_counts"] == {
        "received": 769, "accepted": 763, "duplicate": 0, "excluded": 6, "invalid": 0,
    }
    assert data["wind_models"] == ["era5", "gfs", "icon"] and data["mixing_height_filled"] == ["icon"]
    assert data["fire_product"] == "VIIRS_NOAA20_SP"
    assert [s["name"] for s in data["sources"]] == [
        "NASA FIRMS", "Open-Meteo", "Copernicus ERA5", "geoBoundaries",
    ]
    assert len(data["paths"]) == 54 and sum(p["central"] for p in data["paths"]) == 3
    assert max(len(p["points"]) for p in data["paths"]) == 49
    assert len(data["wind_field"]["u"]) == 17
    # Built with the committed catalogue, which starts after this date.
    assert data["heat_source_check"] is None and data["heat_sources"] == []
    assert data["summary"]["heat_sources"] == 0


def test_wind_field_is_the_model_mean_at_the_blend_level(regression):
    data, ensemble, _ = regression
    grids = ensemble.grids.values()
    expected = sum((g.v10[3][40] + g.v100[3][40]) / 2 for g in grids) / 3
    assert data["wind_field"]["v"][1][40] == pytest.approx(expected, abs=0.005)
    assert data["wind_field"]["times"][1] == "2024-11-11T12:00:00Z"


def test_the_same_inputs_give_the_same_id_and_bytes(recorded, tmp_path, capsys):
    for name in ("a", "b"):
        assert build_v2.main([
            "day", "2024-11-13", "--fixture", str(recorded), "--output", str(tmp_path / name),
        ]) == 0
    for name in ("2024-11-13.json", "index.json"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
    data = json.loads((tmp_path / "a/2024-11-13.json").read_bytes())
    later = {**data, "generated_at": "2026-01-01T00:00:00Z"}
    snapshot_v2.validate_snapshot_v2(later)
    assert snapshot_v2.snapshot_id(later) == data["snapshot_id"]
    assert snapshot_v2.snapshot_id({**data, "status": "disagree"}) != data["snapshot_id"]
    (entry,) = json.loads((tmp_path / "a/index.json").read_bytes())["days"]
    assert entry["sha256"] == sha256((tmp_path / "a/2024-11-13.json").read_bytes()).hexdigest()
    assert entry["top_area"] == {"district": "Muktsar", "country": "IND"}
    assert build_v2.main(["validate", str(tmp_path / "a/2024-11-13.json")]) == 0
    assert str(recorded) not in (tmp_path / "a/2024-11-13.json").read_text(encoding="utf-8")


def test_negative_zero_does_not_reach_the_file():
    assert str(snapshot_v2._round(-0.001, 2)) == "0.0"


def first_supported(data):
    return next(f for f in data["fires"] if f["supported"])


def passed_fire(data):
    return next(f for f in data["fires"] if f["models_passing"])


def swap(items, a, b):
    items[a], items[b] = items[b], items[a]


def zero_shares(data):
    for row in [*data["fires"], *data["areas"], data["unlocated"]]:
        row["share"] = 0.0
        if "top_fire_share" in row:
            row["top_fire_share"] = 0.0
    data["fires"].sort(key=snapshot_v2._fire_order)
    data["areas"].sort(key=snapshot_v2._area_order)


BREAKS = [
    ("snapshot keys", lambda d: d.update(extra=1)),
    ("snapshot keys", lambda d: d.pop("settings")),
    ("Unsupported schema", lambda d: d.update(schema_version=2.0)),
    ("Unsupported model", lambda d: d.update(model_version="other")),
    ("source revision", lambda d: d.update(code_sha="C:/Users/someone")),
    ("Invalid mode", lambda d: d.update(mode="live")),
    ("dataset kind", lambda d: d.update(dataset_kind="live")),
    ("Path jumps", lambda d: d["paths"][0]["points"].__setitem__(1, [28.6, 72.5])),
    ("length or start", lambda d: d["paths"][0]["points"].__setitem__(0, [28.6, 77.2])),
    ("Central path is too short", lambda d: next(
        p for p in d["paths"] if p["central"])["points"].__delitem__(slice(1, None))),
    ("do not total one", lambda d: zero_shares(d)),
    ("canonical ISO", lambda d: d.update(target_at="2024-11-13 09:00:00Z")),
    ("whole UTC hour", lambda d: d.update(target_at="2024-11-13T09:30:00Z")),
    ("snapshot times", lambda d: d.update(generated_at="2024-11-13T08:00:00Z")),
    ("target point", lambda d: d["target"].update(lat=28.0)),
    ("wind failures", lambda d: d.update(wind_failures={"icon": "http://key"})),
    ("Too few", lambda d: d.update(wind_models=["era5"])),
    ("model set", lambda d: d["wind_models"].reverse()),
    ("model set", lambda d: d.update(wind_failures={"icon": "http_503"})),
    ("mixing height", lambda d: d.update(mixing_height_filled=[])),
    ("fire product", lambda d: d.update(fire_product="VIIRS_SNPP_SP")),
    ("recent data", lambda d: d.update(
        mode="latest", wind_models=["gfs", "icon"], wind_failures={"ecmwf": "http_503"})),
    ("Invalid sources", lambda d: d["sources"].pop()),
    ("Settings", lambda d: d["settings"].update(sigma_fraction=0.2)),
    ("fire keys", lambda d: d["fires"][0].update(extra=1)),
    ("fire ID", lambda d: d["fires"][1].update(id=d["fires"][0]["id"])),
    ("outside region", lambda d: d["fires"][0].update(lat=34.0)),
    ("Invalid FRP", lambda d: d["fires"][0].update(frp_mw=float("nan"))),
    ("Invalid FRP", lambda d: d["fires"][0].update(frp_mw=True)),
    ("outside window", lambda d: d["fires"][0].update(acquired_at="2024-11-11T09:00:00Z")),
    ("outside window", lambda d: d["fires"][0].update(acquired_at="2024-11-13T09:01:00Z")),
    ("district", lambda d: d["fires"][0].update(country=None)),
    ("fire share", lambda d: d["fires"][0].update(share=1.5)),
    ("passing models", lambda d: passed_fire(d).update(models_passing=["ecmwf"])),
    ("support flag", lambda d: first_supported(d).update(supported=False)),
    ("closest approach", lambda d: d["fires"][0].update(closest_lag_h=49)),
    ("closest approach", lambda d: passed_fire(d).update(closest_km=None, closest_lag_h=None)),
    ("Fires out of rank", lambda d: swap(d["fires"], 0, 1)),
    ("area keys", lambda d: d["areas"][0].pop("sensitive")),
    ("does not match the fires", lambda d: d["areas"][0].update(district="Nowhere")),
    ("Area missing", lambda d: d["areas"].pop()),
    ("detection count", lambda d: d["areas"][0].update(detection_count=1000)),
    ("supported count", lambda d: d["areas"][0].update(supported_count=0)),
    ("agreeing models", lambda d: d["areas"][0].update(models_agreeing=["gfs", "era5"])),
    ("passes no fire", lambda d: d["areas"][-1].update(models_agreeing=["era5"])),
    ("share does not match", lambda d: d["areas"][0].update(share=d["areas"][0]["share"] + 1e-5)),
    ("Top fire share", lambda d: d["areas"][0].update(top_fire_share=0.0)),
    ("sensitivity", lambda d: d["areas"][0].update(sensitive=1)),
    ("Areas out of rank", lambda d: swap(d["areas"], 0, 1)),
    ("unlocated", lambda d: d.update(unlocated=None)),
    ("detection count", lambda d: d["unlocated"].update(detection_count=1)),
    ("Summary", lambda d: d["summary"].update(supported=189)),
    ("status", lambda d: d.update(status="disagree")),
    ("Counts", lambda d: d["firms_counts"].update(accepted=762, excluded=7)),
    ("Counts", lambda d: d["firms_counts"].update(received=770)),
    ("number of paths", lambda d: d["paths"].pop()),
    ("path settings", lambda d: swap(d["paths"], 0, 1)),
    ("central path", lambda d: d["paths"][0].update(central=True)),
    ("central path", lambda d: next(p for p in d["paths"] if p["central"]).update(central=False)),
    ("length or start", lambda d: d["paths"][0]["points"].pop(0)),
    ("length or start", lambda d: d["paths"][0]["points"].extend([[28.0, 77.0]] * 49)),
    ("path point", lambda d: d["paths"][0]["points"].__setitem__(1, [25.0, 77.0])),
    ("wind field settings", lambda d: d["wind_field"].update(level_weight=1.0)),
    ("wind field times", lambda d: d["wind_field"]["times"].pop()),
    ("wind field grid", lambda d: d["wind_field"]["lats"].reverse()),
    ("number of wind frames", lambda d: d["wind_field"]["u"].pop()),
    ("Invalid wind frame", lambda d: d["wind_field"]["v"][3].pop()),
    ("Invalid wind frame", lambda d: d["wind_field"]["v"][3].__setitem__(0, None)),
    ("snapshot structure", lambda d: d.update(fires=None, target_at=5)),
]


@pytest.mark.parametrize(("message", "change"), BREAKS)
def test_validator_rejects_one_broken_thing(message, change, regression):
    data = copy.deepcopy(regression[0])
    if data["unlocated"] is None:
        pytest.fail("The regression case is expected to hold unlocated detections")
    change(data)
    # Re-sign, so the rule under test rejects it rather than the checksum.
    try:
        data["snapshot_id"] = snapshot_v2.snapshot_id(data)
    except ValueError:
        pass  # NaN cannot be serialized
    expected = "UTC timestamp|snapshot structure" if message == "snapshot structure" else message
    with pytest.raises(ValueError, match=expected):
        snapshot_v2.validate_snapshot_v2(data)


def test_validator_rejects_a_wrong_id(regression):
    data = {**regression[0], "snapshot_id": "0" * 64}
    with pytest.raises(ValueError, match="checksum"):
        snapshot_v2.validate_snapshot_v2(data)


def test_compare_with_v1(recorded, capsys):
    assert build_v2.main(["compare", "2024-11-13", "--fixture", str(recorded)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["detections"] == 763 and result["compared"] == 20
    assert result["overlap"] == len(set(result["v1_top"]) & set(result["v2_top"]))
    assert 0 <= result["v1_top_passed_by_no_model"] <= 20
    assert result["v1_wind"]["speed_ms"] > 0


# Provider stand-ins for the online path.

@lru_cache(maxsize=None)
def steady_wind_body(path):
    return wind_body(path)


def wind_body(path, *, speed=lambda hour: 3.0):
    query = parse_qs(urlsplit(path).query)
    first, last = (date.fromisoformat(query[k][0]) for k in ("start_date", "end_date"))
    start = datetime(first.year, first.month, first.day)
    times = [start + timedelta(hours=h) for h in range(((last - first).days + 1) * 24)]
    names = query["hourly"][0].split(",")
    hourly = {"time": [t.strftime("%Y-%m-%dT%H:%M") for t in times]}
    units = {"time": "iso8601"}
    for name in names:
        if name == "boundary_layer_height":
            hourly[name], units[name] = [500] * len(times), "m"
        elif "speed" in name:
            hourly[name], units[name] = [speed(t) for t in times], "m/s"
        else:
            hourly[name], units[name] = [270] * len(times), "°"
    text = json.dumps({"utc_offset_seconds": 0, "hourly_units": units, "hourly": hourly})
    # Every node is identical apart from its position, so serialize the series once.
    nodes = (f'{{"latitude":{lat},"longitude":{lon},{text[1:]}' for lat, lon in wind_grid.GRID_NODES)
    return ("[" + ",".join(nodes) + "]").encode()


class Providers:
    """Replaces both get_bytes functions and records what was asked."""

    def __init__(self, monkeypatch, key="generated-test-key"):
        monkeypatch.setenv("FIRMS_MAP_KEY", key)
        self.wind, self.firms = [], []
        self.rows_per_day = {}
        self.bad_window_starts = set()
        self.failed_models = set()
        self.fire_lat = "28.6"
        self.wind_budgets = []
        self.availability = {
            "VIIRS_NOAA20_SP": ("2018-04-01", "2026-06-30"),
            "VIIRS_NOAA20_NRT": ("2026-07-01", "2026-12-24"),
        }
        monkeypatch.setattr(wind_grid, "get_bytes", self.get_wind)
        monkeypatch.setattr(firms_client, "get_bytes", self.get_firms)

    def get_wind(self, provider, host, path, **kwargs):
        self.wind.append((host, path))
        self.wind_budgets.append(kwargs["deadline"] - wind_grid.monotonic())
        model = parse_qs(urlsplit(path).query)["models"][0]
        if model in self.failed_models:
            raise ProviderError("open_meteo", "http_503")
        return steady_wind_body(path)

    def get_firms(self, provider, host, path, **kwargs):
        self.firms.append(path)
        parts = path.split("/")
        if parts[2] == "data_availability":
            product = parts[-1]
            return f"data_id,min_date,max_date\n{product},{','.join(self.availability[product])}\n".encode()
        days, start = int(parts[-2]), date.fromisoformat(parts[-1])
        if start in self.bad_window_starts:
            return b"<html>"
        rows = [HEADER]
        for offset in range(days):
            day = start + timedelta(days=offset)
            for n in range(self.rows_per_day.get(day, 1)):
                rows.append(f"{self.fire_lat},{76.9 - n / 1000},{day},0700,10,N20,VIIRS,n\n")
        return "".join(rows).encode()


def run(output, *args):
    return build_v2.main([*args, "--output", str(output)])


def index(output):
    return json.loads((output / "index.json").read_bytes())


def load(output, name):
    data = json.loads((output / f"{name}.json").read_bytes())
    snapshot_v2.validate_snapshot_v2(data)
    return data


def test_range_reuses_wind_blocks(monkeypatch, tmp_path):
    providers = Providers(monkeypatch)
    assert run(tmp_path, "range", "2026-10-01", "2026-10-13") == 0
    dates = [parse_qs(urlsplit(path).query) for _, path in providers.wind]
    assert [(q["start_date"][0], q["end_date"][0]) for q in dates] == (
        [("2026-09-29", "2026-10-12")] * 3 + [("2026-10-11", "2026-10-13")] * 3
    )
    assert len(index(tmp_path)["days"]) == 13
    # A block takes long to serve, and the CLI leaves it its own 180 s.
    assert all(175 < budget <= 180 for budget in providers.wind_budgets)
    # One availability request per product is shared by the whole range.
    assert sum("data_availability" in path for path in providers.firms) == 2
    assert load(tmp_path, "2026-10-13")["fire_product"] == "VIIRS_NOAA20_NRT"


def test_a_block_gives_the_same_grids_as_single_fetches(monkeypatch):
    def speed(t):
        return (t.day * 24 + t.hour) / 100

    seen = []

    def fake(provider, host, path, **kwargs):
        seen.append(parse_qs(urlsplit(path).query))
        return wind_body(path, speed=speed)

    monkeypatch.setattr(wind_grid, "get_bytes", fake)
    model = wind_grid.HISTORICAL_MODELS[0]
    first, last = TARGET, TARGET + timedelta(days=11)
    body = wind_grid.fetch_block(model, first, last)
    assert (seen[0]["start_date"], seen[0]["end_date"]) == (["2024-11-11"], ["2024-11-24"])
    for target in (first, first + timedelta(days=5), last):
        assert wind_grid.parse_grid(body, model, target) == wind_grid.fetch_grid(model, target)
    with pytest.raises(ValueError, match="14 whole days"):
        wind_grid.fetch_block(model, first, first + timedelta(days=12))


def test_model_set_changes_at_ten_days(monkeypatch, tmp_path):
    ten = NOW - timedelta(days=10)
    assert build_v2.models_for(ten, NOW) == wind_grid.HISTORICAL_MODELS
    assert build_v2.models_for(ten + timedelta(hours=1), NOW) == wind_grid.LIVE_MODELS
    providers = Providers(monkeypatch)
    assert run(tmp_path, "range", "2026-12-14", "2026-12-15", "--hour", "12") == 0
    assert load(tmp_path, "2026-12-14")["wind_models"] == ["era5", "gfs", "icon"]
    assert load(tmp_path, "2026-12-15")["wind_models"] == ["gfs", "icon", "ecmwf"]
    assert len(providers.wind) == 6


def test_one_failed_day_keeps_the_others_and_resume_fetches_only_it(monkeypatch, tmp_path, capsys):
    providers = Providers(monkeypatch)
    providers.bad_window_starts = {date(2026, 9, 30)}
    assert run(tmp_path, "range", "2026-10-01", "2026-10-03") == 1
    assert "2026-10-02 failed (invalid_header)" in capsys.readouterr().out
    days = index(tmp_path)["days"]
    assert [d["status"] == "failed" for d in days] == [False, True, False]
    assert days[1] == {
        "date": "2026-10-02", "target_at": "2026-10-02T09:00:00Z", "status": "failed",
        "error": "invalid_header", "attempted_at": "2026-12-24T12:00:00Z",
    }
    assert not (tmp_path / "2026-10-02.json").exists()

    kept = (tmp_path / "2026-10-01.json").read_bytes()
    providers.bad_window_starts = set()
    providers.firms.clear()
    providers.wind.clear()
    assert run(tmp_path, "range", "2026-10-01", "2026-10-03") == 0
    assert [p.split("/")[-1] for p in providers.firms if "/area/" in p] == ["2026-09-30"]
    assert len(providers.wind) == 3
    assert (tmp_path / "2026-10-01.json").read_bytes() == kept
    assert all(d["status"] != "failed" for d in index(tmp_path)["days"])

    providers.firms.clear()
    providers.wind.clear()
    assert run(tmp_path, "range", "2026-10-01", "2026-10-03") == 0
    # Only the availability check, to know each day's product is still the right one.
    assert all("data_availability" in p for p in providers.firms) and providers.wind == []
    assert run(tmp_path, "range", "2026-10-01", "2026-10-03", "--force") == 0
    assert sum("/area/" in p for p in providers.firms) == 3 and len(providers.wind) == 3


def test_an_invalid_file_or_other_hour_is_rebuilt(monkeypatch, tmp_path):
    providers = Providers(monkeypatch)
    assert run(tmp_path, "range", "2026-10-01", "2026-10-02") == 0
    (tmp_path / "2026-10-01.json").write_bytes(b"{}")
    providers.firms.clear()
    assert run(tmp_path, "range", "2026-10-01", "2026-10-02") == 0
    assert sum("/area/" in p for p in providers.firms) == 1
    providers.firms.clear()
    assert run(tmp_path, "range", "2026-10-01", "2026-10-02", "--hour", "10") == 0
    assert sum("/area/" in p for p in providers.firms) == 2


def test_default_date_rule():
    def day(text, supported, complete=True):
        return {"date": text, "supported": supported, "status": "agree", "complete": complete}

    days = [day("2024-11-13", 190), day("2026-10-01", 5), day("2026-10-02", 9), day("2026-10-03", 9)]
    assert build_v2.default_date(days) == "2026-10-02"
    assert build_v2.default_date(days[::-1]) == "2026-10-02"
    failed = {"date": "2027-01-01", "status": "failed", "error": "x"}
    assert build_v2.default_date([*days, failed]) == "2026-10-02"
    assert build_v2.default_date([failed]) is None


def test_index_default_date_comes_from_the_built_days(monkeypatch, tmp_path):
    providers = Providers(monkeypatch)
    providers.rows_per_day = {date(2026, 10, 2): 4, date(2026, 10, 4): 4}
    assert run(tmp_path, "range", "2026-10-01", "2026-10-05") == 0
    listed = index(tmp_path)
    supported = [d["supported"] for d in listed["days"]]
    # Two days are equally busy; the earlier one wins.
    assert supported == [1, 4, 1, 4, 1]
    assert listed["default_date"] == "2026-10-02"


@pytest.mark.parametrize("args", [
    ("day", "2026-12-25"), ("day", "2026-12-24", "--hour", "13"), ("day", "2019-12-31"),
    ("range", "2026-12-23", "2026-12-25"), ("range", "2026-10-02", "2026-10-01"),
])
def test_dates_out_of_bounds_are_rejected_before_any_request(args, monkeypatch, tmp_path):
    providers = Providers(monkeypatch)
    with pytest.raises(SystemExit) as error:
        run(tmp_path, *args)
    assert error.value.code != 0
    assert providers.firms == providers.wind == [] and not list(tmp_path.iterdir())


@pytest.mark.parametrize("args", [("latest",), ("day", "2026-10-01"), ("range", "2026-10-01", "2026-10-02")])
def test_missing_key_fails_before_any_request(args, monkeypatch, tmp_path, capsys):
    providers = Providers(monkeypatch)
    monkeypatch.delenv("FIRMS_MAP_KEY")
    with pytest.raises(SystemExit) as error:
        run(tmp_path, *args)
    assert error.value.code == 1 and "missing_key" in capsys.readouterr().err
    assert providers.firms == providers.wind == [] and not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure", ["transport", "body"])
def test_key_never_appears_in_output_errors_or_files(failure, monkeypatch, tmp_path, capsys, caplog):
    sentinel = uuid4().hex
    monkeypatch.setenv("FIRMS_MAP_KEY", sentinel)
    asked = []

    def response(host, path, timeout):
        asked.append(path)
        if failure == "transport":
            raise OSError(f"https://{host}{path}")
        return 200, None, f"Invalid MAP_KEY: {sentinel}".encode()

    monkeypatch.setattr(provider_http, "_get_once", response)
    monkeypatch.setattr(provider_http, "sleep", lambda delay: None)
    assert run(tmp_path, "range", "2026-10-01", "2026-10-02") == 1
    with pytest.raises(SystemExit):
        run(tmp_path, "latest")
    with pytest.raises(ProviderError) as error:
        firms_client.data_availability("VIIRS_NOAA20_NRT")
    assert error.value.__context__ is None
    assert any(sentinel in path for path in asked)
    captured = capsys.readouterr()
    emitted = [captured.out, captured.err, caplog.text, "".join(traceback.format_exception(error.value))]
    emitted += [p.read_text(encoding="utf-8") for p in tmp_path.iterdir()]
    assert all(sentinel not in text for text in emitted)


def test_successful_files_hold_no_key(monkeypatch, tmp_path, capsys):
    sentinel = uuid4().hex
    Providers(monkeypatch, key=sentinel)
    assert run(tmp_path, "day", "2026-10-01") == 0
    assert run(tmp_path, "latest") == 0
    captured = capsys.readouterr()
    assert sentinel not in captured.out + captured.err
    assert all(sentinel.encode() not in p.read_bytes() for p in tmp_path.iterdir())


def test_latest_with_quiet_fires(monkeypatch, tmp_path):
    providers = Providers(monkeypatch)
    providers.rows_per_day = {date(2026, 12, d): 0 for d in (22, 23, 24)}
    assert run(tmp_path, "latest") == 0
    data = load(tmp_path, "latest")
    assert data["mode"] == "latest" and data["status"] == "none_near"
    assert data["fires"] == data["areas"] == [] and data["unlocated"] is None
    assert data["target_at"] == "2026-12-24T12:00:00Z" and len(data["paths"]) == 54
    assert data["fire_product"] == "VIIRS_NOAA20_NRT"
    assert not any("data_availability" in p for p in providers.firms)


def test_one_failed_wind_model_is_shown(monkeypatch, tmp_path):
    providers = Providers(monkeypatch)
    providers.failed_models = {"icon_seamless"}
    assert run(tmp_path, "latest") == 0
    data = load(tmp_path, "latest")
    assert data["wind_models"] == ["gfs", "ecmwf"] and data["wind_failures"] == {"icon": "http_503"}
    assert len(data["paths"]) == 36 and data["mixing_height_filled"] == []
    providers.failed_models = {"icon_seamless", "gfs_seamless"}
    assert run(tmp_path, "day", "2026-10-01") == 1
    assert index(tmp_path)["days"][0]["error"] == "too_few_models"


def test_wind_requests_are_spaced_in_a_range(monkeypatch):
    waits, clock = [], [100.0]
    monkeypatch.setattr(build_v2, "monotonic", lambda: clock[0])
    monkeypatch.setattr(build_v2, "sleep", waits.append)
    monkeypatch.setattr(wind_grid, "fetch_block", lambda *args: b"")
    online = build_v2.Online(build_v2._WIND_SPACING_SECONDS)
    for _ in range(3):
        online.wind(None, TARGET, TARGET)
    assert waits == pytest.approx([build_v2._WIND_SPACING_SECONDS] * 2)
    assert 81 * 60 / build_v2._WIND_SPACING_SECONDS <= 600


def test_fixture_output_stays_out_of_the_site(recorded):
    with pytest.raises(SystemExit) as error:
        build_v2.main(["day", "2024-11-13", "--fixture", str(recorded)])
    assert error.value.code == 2


@pytest.mark.parametrize(("sp", "nrt", "chosen"), [
    (("2018-04-01", "2026-10-03"), ("2026-07-01", "2026-12-24"), "VIIRS_NOAA20_SP"),
    (("2018-04-01", "2026-10-02"), ("2026-07-01", "2026-12-24"), "VIIRS_NOAA20_NRT"),
    (("2026-10-02", "2026-12-01"), ("2026-10-01", "2026-10-03"), "VIIRS_NOAA20_NRT"),
    (("2018-04-01", "2026-06-30"), ("2026-10-02", "2026-12-24"), None),
])
def test_product_choice(sp, nrt, chosen):
    ranges = {"VIIRS_NOAA20_SP": sp, "VIIRS_NOAA20_NRT": nrt}
    target = datetime(2026, 10, 3, 9, tzinfo=timezone.utc)

    def availability(product):
        return tuple(map(date.fromisoformat, ranges[product]))

    if chosen:
        assert firms_client.choose_product(target, availability) == chosen
    else:
        with pytest.raises(ProviderError, match="window_not_available"):
            firms_client.choose_product(target, availability)


def test_availability_is_read_from_its_endpoint(monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "generated-test-key")

    def fake(provider, host, path, **kwargs):
        assert path == "/api/data_availability/csv/generated-test-key/VIIRS_NOAA20_SP"
        return b"data_id,min_date,max_date\nVIIRS_NOAA20_SP,2018-04-01,2026-06-30\n"

    monkeypatch.setattr(firms_client, "get_bytes", fake)
    assert firms_client.data_availability("VIIRS_NOAA20_SP") == (date(2018, 4, 1), date(2026, 6, 30))


@pytest.mark.parametrize("body", [
    b"", b"Invalid MAP_KEY", b"data_id,min_date,max_date\n",
    b"data_id,max_date,min_date\nVIIRS_NOAA20_SP,2026-01-01,2026-01-02\n",
    b"data_id,min_date,max_date\nVIIRS_NOAA20_SP,2026-01-02,2026-01-01\n",
    b"data_id,min_date,max_date\nVIIRS_NOAA20_SP,20260101,2026-01-02\n",
    b"data_id,min_date,max_date\nVIIRS_NOAA20_SP,2026-01-01\n",
    b"data_id,min_date,max_date\nMODIS_SP,2026-01-01,2026-01-02\n",
])
def test_availability_is_parsed_strictly(body, monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "generated-test-key")
    monkeypatch.setattr(firms_client, "get_bytes", lambda *args, **kwargs: body)
    with pytest.raises(ProviderError, match="invalid_availability") as error:
        firms_client.data_availability("VIIRS_NOAA20_SP")
    assert error.value.__context__ is None


def row(day, lat="28.6", frp="10"):
    return f"{lat},76.9,{day},0700,{frp},N20,VIIRS,n\n"


def test_window_accepts_only_noaa20(monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "generated-test-key")
    paths = []

    def fake(provider, host, path, **kwargs):
        paths.append(path)
        return HEADER.encode()

    monkeypatch.setattr(firms_client, "get_bytes", fake)
    for product in firms_client.WINDOW_PRODUCTS:
        assert firms_client.fetch_window(TARGET, product).product == product
        assert paths[-1].endswith(f"/{product}/73.5,27,79,33/3/2024-11-11")
    with pytest.raises(ValueError, match="NOAA-20"):
        firms_client.fetch_window(TARGET, "VIIRS_SNPP_SP")


def test_range_splits_into_five_days_and_merges_duplicates(monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "generated-test-key")
    bodies = [
        HEADER + row("2026-10-01") + row("2026-10-06"),
        # The second request repeats a row from the neighbouring chunk.
        HEADER + row("2026-10-06") + row("2026-10-07") + row("2026-10-13"),
        HEADER + row("2026-10-11"),
    ]
    paths = []

    def fake(provider, host, path, **kwargs):
        paths.append(path)
        return bodies[len(paths) - 1].encode()

    monkeypatch.setattr(firms_client, "get_bytes", fake)
    batch = firms_client.fetch_range(date(2026, 10, 1), date(2026, 10, 12), "VIIRS_NOAA20_SP")
    assert [p.split("/")[-2:] for p in paths] == [
        ["5", "2026-10-01"], ["5", "2026-10-06"], ["2", "2026-10-11"],
    ]
    assert [f["acquired_at"][:10] for f in batch.fires] == [
        "2026-10-01", "2026-10-06", "2026-10-07", "2026-10-11",
    ]
    assert batch.counts == firms_client.FireCounts(received=6, accepted=4, duplicate=1, excluded=1)


def test_range_rejects_a_conflicting_duplicate_across_chunks(monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "generated-test-key")
    bodies = iter([HEADER + row("2026-10-06"), HEADER + row("2026-10-06", frp="11")])
    monkeypatch.setattr(firms_client, "get_bytes", lambda *args, **kwargs: next(bodies).encode())
    with pytest.raises(ProviderError, match="invalid_records") as error:
        firms_client.fetch_range(date(2026, 10, 1), date(2026, 10, 6), "VIIRS_NOAA20_SP")
    assert error.value.counts.invalid == {"conflicting_duplicate": 1}


def test_default_date_prefers_complete_days_and_the_burning_season():
    def day(text, supported, complete=True):
        return {"date": text, "supported": supported, "status": "agree", "complete": complete}

    partial = day("2026-10-09", 99, complete=False)
    assert build_v2.default_date([day("2026-10-02", 5), partial]) == "2026-10-02"
    assert build_v2.default_date([partial, day("2026-10-08", 1, complete=False)]) == "2026-10-09"
    days = [day("2026-10-02", 5), day("2026-11-30", 5), day("2026-12-20", 50), day("2027-05-01", 99)]
    assert build_v2.default_date(days) == "2026-10-02"
    assert build_v2.default_date(days[2:]) == "2027-05-01"


# Values of the regression case, worked out from the raw inputs.

def raw_fires():
    with (FIXTURES / "snapshot_v2/fires.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            clock = row["acq_time"].zfill(4)
            when = datetime.fromisoformat(f"{row['acq_date']}T{clock[:2]}:{clock[2:]}:00+00:00")
            if TARGET - timedelta(hours=48) < when <= TARGET:
                yield float(row["latitude"]), float(row["longitude"]), when, float(row["frp"])


def raw_motion(model, node, when, level):
    raw = json.loads(gzip.decompress((FIXTURES / f"wind_grid/{model}.json.gz").read_bytes()))
    hourly = raw[node]["hourly"]
    i = hourly["time"].index(when.strftime("%Y-%m-%dT%H:%M"))
    towards = math.radians(hourly[f"wind_direction_{level}"][i] + 180)
    speed = hourly[f"wind_speed_{level}"][i]
    return speed * math.sin(towards), speed * math.cos(towards)


def test_fire_values_and_areas_match_the_raw_detections(regression):
    data = regression[0]
    raw = {(round(lat, 5), round(lon, 5), when): frp for lat, lon, when, frp in raw_fires()}
    assert len(raw) == len(data["fires"]) == 763
    for fire in data["fires"]:
        key = fire["lat"], fire["lon"], datetime.fromisoformat(fire["acquired_at"])
        assert fire["frp_mw"] == pytest.approx(raw[key], abs=0.005)
    counts = {}
    for lat, lon, *_ in raw:
        counts[districts.locate(lat, lon)] = counts.get(districts.locate(lat, lon), 0) + 1
    assert {(a["country"], a["district"]): a["detection_count"] for a in data["areas"]} == {
        place: n for place, n in counts.items() if place
    }
    first = data["areas"][:6]
    assert [a["district"] for a in first] == [
        "Muktsar", "Sangrur", "Mansa", "Hanumangarh", "Bathinda", "Faridkot",
    ]
    assert [a["share"] for a in first] == pytest.approx(
        [0.1073, 0.0978, 0.0698, 0.2803, 0.0579, 0.0565], abs=1e-4,
    )
    assert [a["sensitive"] for a in first] == [False, False, False, False, True, True]


def test_closest_approach_matches_a_separate_calculation(regression):
    data, ensemble, _ = regression
    paths = trajectory.trace_ensemble(ensemble)
    for fire in data["fires"][::40]:
        lag = (TARGET - datetime.fromisoformat(fire["acquired_at"])).total_seconds() / 3600
        best = min(
            (haversine_km(fire["lat"], fire["lon"], path.lats[n], path.lons[n]), n / 4)
            for path in paths
            for n in (math.floor((lag + tau) * 4 + 0.5) for tau in range(-3, 4) if 0 <= lag + tau <= 48)
            if n < len(path.lats)
        )
        assert fire["closest_km"] == pytest.approx(best[0], abs=0.06)
        assert fire["closest_lag_h"] == best[1]


def test_paths_are_the_traces_at_whole_hours(regression):
    data, ensemble, _ = regression
    for row in data["paths"][::5]:
        path = trajectory.trace(
            ensemble.grids[row["model"]], row["level_weight"], row["rotation_deg"], row["speed_factor"],
        )
        hours = (len(path.lats) - 1) // 4
        assert len(row["points"]) == hours + 1
        for hour in (0, 1, hours):
            assert row["points"][hour] == pytest.approx(
                [path.lats[hour * 4], path.lons[hour * 4]], abs=6e-5,
            )


def test_wind_field_components_match_the_raw_responses(regression):
    field = regression[0]["wind_field"]
    for frame, node in ((1, 40), (16, 7)):
        when = datetime.fromisoformat(field["times"][frame])
        motions = [
            raw_motion(model, node, when, level)
            for model in ("era5", "gfs", "icon") for level in ("10m", "100m")
        ]
        east, north = (math.fsum(values) / 6 for values in zip(*motions))
        assert field["u"][frame][node] == pytest.approx(east, abs=0.006)
        assert field["v"][frame][node] == pytest.approx(north, abs=0.006)


def test_compare_against_a_separate_v1_ranking(recorded, regression, capsys):
    assert build_v2.main(["compare", "2024-11-13", "--fixture", str(recorded)]) == 0
    result = json.loads(capsys.readouterr().out)
    lat, lon = LIVE_TARGET
    north, east = lat - 28, lon - 77
    weights = {
        (28, 77): (1 - north) * (1 - east), (28, 78): (1 - north) * east,
        (29, 77): north * (1 - east), (29, 78): north * east,
    }
    u, v = (
        sum(w * raw_motion("era5", wind_grid.GRID_NODES.index(node), TARGET, "10m")[axis]
            for node, w in weights.items())
        for axis in (0, 1)
    )
    speed, towards = math.hypot(u, v), math.degrees(math.atan2(u, v)) % 360
    assert result["v1_wind"] == {"speed_ms": 3.04, "towards_deg": 130.0}
    assert (speed, towards) == (pytest.approx(3.04, abs=0.005), pytest.approx(130.0, abs=0.05))
    hours = (TARGET - REFERENCE_TIME).total_seconds() / 3600
    old = ranking.rank_fires(
        regression[2].fires, {"speed_ms": speed, "dir_deg": towards}, {"lat": lat, "lon": lon}, hours,
    )
    assert result["v1_top"] == [row["fire_id"] for row in old[:20]]
    assert result["v2_top"] == [fire["id"] for fire in regression[0]["fires"][:20]]
    assert result["overlap"] == 0 and result["v1_top_passed_by_no_model"] == 0


def test_compare_counts_fires_no_model_passes(regression):
    far = [
        {**fire, "id": f"far{n}", "lat": 27.1, "lon": 78.6 + n / 10}
        for n, fire in enumerate(regression[2].fires[:3])
    ]
    result = build_v2.compare_rankings(regression[1], far)
    assert result["compared"] == 3 and result["v1_top_passed_by_no_model"] == 3


def test_all_zero_power_is_a_valid_snapshot(regression):
    _, ensemble, batch = regression
    powerless = firms_client.FireBatch(
        batch.product, batch.bbox, batch.window_start, batch.window_end,
        [{**fire, "frp": 0.0} for fire in batch.fires], batch.counts,
    )
    data = snapshot_v2.make_snapshot_v2(
        mode="archive", dataset_kind="fixture", code_sha=SHA, generated_at=TARGET,
        ensemble=ensemble, batch=powerless,
    )
    assert data["status"] == "disagree" and {f["share"] for f in data["fires"]} == {0.0}


# The index and resume.

def test_index_entries_describe_their_own_day(monkeypatch, tmp_path):
    providers = Providers(monkeypatch)
    providers.availability["VIIRS_NOAA20_SP"] = ("2018-04-01", "2026-12-14")
    assert run(tmp_path, "range", "2026-12-14", "2026-12-15", "--hour", "12") == 0
    days = index(tmp_path)["days"]
    assert [(d["target_at"], d["models"], d["product"], d["complete"], d["failures"]) for d in days] == [
        ("2026-12-14T12:00:00Z", ["era5", "gfs", "icon"], "VIIRS_NOAA20_SP", True, {}),
        ("2026-12-15T12:00:00Z", ["gfs", "icon", "ecmwf"], "VIIRS_NOAA20_NRT", True, {}),
    ]
    data = load(tmp_path, "2026-12-14")
    assert data["generated_at"] == "2026-12-24T12:00:00Z" and data["dataset_kind"] == "observations"


def test_none_near_day_names_no_top_area(monkeypatch, tmp_path):
    providers = Providers(monkeypatch)
    providers.fire_lat = "32.9"
    assert run(tmp_path, "day", "2026-10-01") == 0
    assert load(tmp_path, "2026-10-01")["areas"]
    (entry,) = index(tmp_path)["days"]
    assert entry["status"] == "none_near" and entry["top_area"] is None


def test_incomplete_day_is_flagged_and_rebuilt(monkeypatch, tmp_path, capsys):
    providers = Providers(monkeypatch)
    providers.failed_models = {"icon_seamless"}
    assert run(tmp_path, "range", "2026-10-01", "2026-10-01") == 0
    assert "WARNING 2026-10-01 is incomplete: missing wind from icon (http_503)" in capsys.readouterr().out
    (entry,) = index(tmp_path)["days"]
    assert not entry["complete"] and entry["failures"] == {"icon": "http_503"}
    providers.failed_models = set()
    assert run(tmp_path, "range", "2026-10-01", "2026-10-01") == 0
    assert "rebuilding: wind models are missing" in capsys.readouterr().out
    assert index(tmp_path)["days"][0]["complete"]


def test_resume_rebuilds_when_the_date_calls_for_other_inputs(monkeypatch, tmp_path, capsys):
    providers = Providers(monkeypatch)
    args = ("range", "2026-12-15", "2026-12-15", "--hour", "12")
    assert run(tmp_path, *args) == 0

    def rebuilt(reason):
        providers.firms.clear()
        assert run(tmp_path, *args) == 0
        out = capsys.readouterr().out
        assert (f"rebuilding: {reason}" in out) if reason else ("2026-12-15 kept" in out)
        return sum("/area/" in path for path in providers.firms)

    capsys.readouterr()
    assert rebuilt(None) == 0
    # One availability query per product, however many days are checked.
    assert sum("data_availability" in path for path in providers.firms) == 2
    monkeypatch.setattr(build_v2, "_now", lambda: NOW + timedelta(days=7))
    assert rebuilt("this date now calls for other wind models") == 1
    assert load(tmp_path, "2026-12-15")["wind_models"] == ["era5", "gfs", "icon"]
    providers.availability["VIIRS_NOAA20_SP"] = ("2018-04-01", "2026-12-20")
    assert rebuilt("the fire product is now VIIRS_NOAA20_SP") == 1
    assert rebuilt(None) == 0


def test_a_day_built_within_24_hours_is_rebuilt(monkeypatch, tmp_path, capsys):
    providers = Providers(monkeypatch)
    args = ("range", "2026-12-23", "2026-12-24", "--hour", "12")
    assert run(tmp_path, *args) == 0
    providers.firms.clear()
    capsys.readouterr()
    assert run(tmp_path, *args) == 0
    out = capsys.readouterr().out
    assert "2026-12-23 kept" in out
    assert "2026-12-24 rebuilding: built less than 24 h after its target" in out


def test_failed_rebuild_keeps_the_file_until_a_later_success(monkeypatch, tmp_path):
    providers = Providers(monkeypatch)
    assert run(tmp_path, "day", "2026-10-02") == 0
    before = index(tmp_path)["days"][0]
    providers.bad_window_starts = {date(2026, 9, 30)}
    assert run(tmp_path, "day", "2026-10-02", "--hour", "10") == 1
    failure = {"code": "invalid_header", "attempted_at": "2026-12-24T12:00:00Z", "hour": 10}
    assert index(tmp_path)["days"] == [{**before, "last_failure": failure}]
    # Kept through a later run for other days.
    assert run(tmp_path, "day", "2026-10-05") == 0
    assert index(tmp_path)["days"][0]["last_failure"] == failure
    providers.bad_window_starts = set()
    assert run(tmp_path, "day", "2026-10-02") == 0
    assert "last_failure" not in index(tmp_path)["days"][0]


def test_earlier_failures_stay_listed(monkeypatch, tmp_path):
    providers = Providers(monkeypatch)
    providers.bad_window_starts = {date(2026, 9, 30)}
    assert run(tmp_path, "day", "2026-10-02") == 1
    assert run(tmp_path, "day", "2026-10-05") == 0
    assert run(tmp_path, "day", "2026-10-06") == 0
    assert [(d["date"], d["status"] == "failed") for d in index(tmp_path)["days"]] == [
        ("2026-10-02", True), ("2026-10-05", False), ("2026-10-06", False),
    ]


def test_a_file_named_for_another_date_is_not_listed(monkeypatch, tmp_path, capsys):
    Providers(monkeypatch)
    assert run(tmp_path, "day", "2026-10-01") == 0
    (tmp_path / "2026-10-05.json").write_bytes((tmp_path / "2026-10-01.json").read_bytes())
    assert run(tmp_path, "day", "2026-10-03") == 0
    assert [d["date"] for d in index(tmp_path)["days"]] == ["2026-10-01", "2026-10-03"]
    capsys.readouterr()
    assert run(tmp_path, "range", "2026-10-05", "2026-10-05") == 0
    assert "holds another date" in capsys.readouterr().out


def test_an_interrupted_run_leaves_no_stale_hash(monkeypatch, tmp_path):
    providers = Providers(monkeypatch)
    assert run(tmp_path, "range", "2026-10-01", "2026-10-02") == 0
    real = build_v2.write_snapshot_v2
    providers.rows_per_day = {date(2026, 10, 2): 3}

    def interrupted(data, output):
        real(data, output)
        if output.name == "2026-10-02.json":
            raise KeyboardInterrupt

    monkeypatch.setattr(build_v2, "write_snapshot_v2", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, "range", "2026-10-01", "2026-10-03", "--force")
    listed = index(tmp_path)["days"]
    assert [d["date"] for d in listed] == ["2026-10-01"]
    for day in listed:
        assert day["sha256"] == sha256((tmp_path / day["file"]).read_bytes()).hexdigest()


def test_each_finished_day_is_indexed_at_once(monkeypatch, tmp_path):
    Providers(monkeypatch)
    real = build_v2.write_snapshot_v2

    def interrupted(data, output):
        if output.name == "2026-10-03.json":
            raise KeyboardInterrupt
        real(data, output)

    monkeypatch.setattr(build_v2, "write_snapshot_v2", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, "range", "2026-10-01", "2026-10-03")
    assert [d["date"] for d in index(tmp_path)["days"]] == ["2026-10-01", "2026-10-02"]


def test_a_failed_day_prints_no_exception_text(monkeypatch, tmp_path, capsys):
    Providers(monkeypatch)
    sentinel = uuid4().hex

    def broken(data, output):
        raise OSError(f"C:/private/{sentinel}")

    monkeypatch.setattr(build_v2, "write_snapshot_v2", broken)
    assert run(tmp_path, "day", "2026-10-01") == 1
    captured = capsys.readouterr()
    assert "2026-10-01 failed (OSError)" in captured.out
    assert sentinel not in captured.out + captured.err + (tmp_path / "index.json").read_text()


# Fixtures.

def test_fixture_files_are_refused_for_the_public_site(recorded, monkeypatch, tmp_path):
    assert run(tmp_path, "day", "2024-11-13", "--fixture", str(recorded)) == 0
    assert load(tmp_path, "2024-11-13")["dataset_kind"] == "fixture"
    monkeypatch.setattr(build_v2, "_SITE", tmp_path)
    with pytest.raises(ValueError, match="not allowed in the public site"):
        build_v2.Index(tmp_path)


def test_resume_does_not_keep_a_fixture_for_a_real_build(recorded, monkeypatch, tmp_path, capsys):
    assert run(tmp_path, "day", "2024-11-13", "--fixture", str(recorded)) == 0
    providers = Providers(monkeypatch)
    providers.availability["VIIRS_NOAA20_SP"] = ("2018-04-01", "2026-06-30")
    capsys.readouterr()
    assert run(tmp_path, "range", "2024-11-13", "2024-11-13") == 0
    assert "rebuilding: holds another kind of data" in capsys.readouterr().out
    assert load(tmp_path, "2024-11-13")["dataset_kind"] == "observations"


def test_a_fixture_names_its_own_models_and_product(recorded, tmp_path, capsys):
    folder = tmp_path / "live"
    folder.mkdir()
    (folder / "fires.csv").write_bytes((recorded / "fires.csv").read_bytes())
    for key in ("gfs", "icon"):
        (folder / f"{key}.json.gz").write_bytes((FIXTURES / f"wind_grid/{key}.json.gz").read_bytes())
    manifest = {"product": "VIIRS_NOAA20_NRT", "models": ["gfs", "icon", "ecmwf"]}
    (folder / "fixture.json").write_text(json.dumps(manifest))
    out = tmp_path / "out"
    assert run(out, "day", "2024-11-13", "--fixture", str(folder)) == 0
    data = load(out, "2024-11-13")
    assert data["fire_product"] == "VIIRS_NOAA20_NRT" and data["wind_models"] == ["gfs", "icon"]
    assert data["wind_failures"] == {"ecmwf": "fixture_missing"}
    assert "WARNING 2024-11-13 is incomplete" in capsys.readouterr().out
    (folder / "fixture.json").write_text(json.dumps({**manifest, "models": ["gfs"]}))
    with pytest.raises(SystemExit):
        run(out, "day", "2024-11-13", "--fixture", str(folder))


def test_fetch_block_has_its_own_budget(monkeypatch):
    seen = []
    monkeypatch.setattr(wind_grid, "monotonic", lambda: 500.0)
    monkeypatch.setattr(wind_grid, "get_bytes", lambda *args, **kwargs: seen.append(kwargs) or b"")
    wind_grid.fetch_block(wind_grid.HISTORICAL_MODELS[0], TARGET, TARGET)
    assert seen == [{"deadline": 680.0, "compressed": True}]


# Repeated heat sources.

@pytest.fixture(scope="module")
def heated(regression):
    """The regression case with its three strongest ranked places treated as heat sources."""
    plain, ensemble, batch = regression
    places = {(f["lat"], f["lon"]) for f in plain["fires"][:3]}
    points = [(f["lat"], f["lon"]) for f in batch.fires if (round(f["lat"], 5), round(f["lon"], 5)) in places]
    with pytest.MonkeyPatch.context() as patch:
        use_catalogue(patch, *points, start=date(2024, 10, 1))
        data = snapshot_v2.make_snapshot_v2(
            mode="archive", dataset_kind="fixture", code_sha=SHA, generated_at=TARGET,
            ensemble=ensemble, batch=batch,
        )
    return data, points


def test_heat_sources_leave_the_ranking(regression, heated):
    plain, batch = regression[0], regression[2]
    data, points = heated
    repeated = {r["id"] for r in data["heat_sources"]}
    assert repeated == {
        f["id"] for f in batch.fires
        if any(haversine_km(f["lat"], f["lon"], *p) <= 0.4 for p in points)
    }
    assert len(repeated) >= 3
    assert repeated.isdisjoint(f["id"] for f in data["fires"])
    kept = 763 - len(repeated)
    assert data["summary"]["heat_sources"] == len(repeated)
    assert data["summary"]["detections"] == len(data["fires"]) == kept
    assert sum(a["detection_count"] for a in data["areas"]) + data["unlocated"]["detection_count"] == kept
    assert data["firms_counts"] == plain["firms_counts"]
    assert sum(f["share"] for f in data["fires"]) == pytest.approx(1, abs=1e-5)
    assert [a["share"] for a in data["areas"]] != [a["share"] for a in plain["areas"]]
    rows = {f["id"]: f for f in plain["fires"]}
    for r in data["heat_sources"]:
        assert r == {key: rows[r["id"]][key] for key in r}
    order = [(r["acquired_at"], r["id"]) for r in data["heat_sources"]]
    assert order == sorted(order)
    assert data["heat_source_check"] == {
        "radius_km": 0.4, "min_dates": 5, "min_span_days": 21, "period_start": "2024-10-01",
        "period_end": "2026-11-30", "product": "VIIRS_NOAA20_NRT", "reference_count": 100,
        "points_sha256": sha256(snapshot_v2.canonical(sorted(set(points)))).hexdigest(),
    }


def check(**changes):
    return lambda d: d["heat_source_check"].update(changes)


def heat(**changes):
    return lambda d: d["heat_sources"][0].update(changes)


HEAT_BREAKS = [
    ("without a check", lambda d: d.update(heat_source_check=None)),
    ("check keys", check(extra=1)),
    ("source rule", check(radius_km=0)),
    ("source rule", check(radius_km=float("inf"))),
    ("source rule", check(min_dates=0)),
    ("Invalid count", check(min_span_days=-1)),
    ("Invalid count", check(reference_count=1.5)),
    ("source period", check(period_start="2024-11-14")),
    ("source period", check(period_end="2024-09-30")),
    ("source period", check(period_start="20241001")),
    ("source product", check(product="VIIRS_SNPP_SP")),
    ("source checksum", check(points_sha256="0")),
    ("source list", lambda d: d.update(heat_sources=None)),
    ("source keys", heat(share=0.0)),
    ("fire ID", lambda d: d["heat_sources"][0].update(id=d["fires"][0]["id"])),
    ("fire ID", lambda d: d["heat_sources"][1].update(id=d["heat_sources"][0]["id"])),
    ("outside region", heat(lat=34.0)),
    ("Invalid FRP", heat(frp_mw=-1)),
    ("outside window", heat(acquired_at="2024-11-11T09:00:00Z")),
    ("district", heat(country="")),
    ("out of order", lambda d: d["heat_sources"].reverse()),
    ("Summary", lambda d: d["summary"].update(heat_sources=0)),
    ("Counts", lambda d: d["heat_sources"].pop() and d["summary"].update(
        heat_sources=len(d["heat_sources"]))),
]


@pytest.mark.parametrize(("message", "change"), HEAT_BREAKS)
def test_validator_rejects_one_broken_heat_field(message, change, heated):
    data = copy.deepcopy(heated[0])
    snapshot_v2.validate_snapshot_v2(data)
    change(data)
    try:
        data["snapshot_id"] = snapshot_v2.snapshot_id(data)
    except ValueError:
        pass  # inf cannot be serialized
    with pytest.raises(ValueError, match=message):
        snapshot_v2.validate_snapshot_v2(data)


@pytest.mark.parametrize("command", ["day", "latest"])
def test_a_day_whose_only_supported_fire_is_a_source_is_none_near(command, monkeypatch, tmp_path):
    providers = Providers(monkeypatch)
    providers.rows_per_day = {date(2026, 12, d): 0 for d in (22, 23)}
    args = ("day", "2026-10-01") if command == "day" else ("latest",)
    name = "2026-10-01" if command == "day" else "latest"
    assert run(tmp_path, *args) == 0
    before = load(tmp_path, name)
    assert before["status"] != "none_near" and before["summary"]["supported"] >= 1
    use_catalogue(monkeypatch, *((f["lat"], f["lon"]) for f in before["fires"] if f["supported"]))
    assert run(tmp_path, *args) == 0
    after = load(tmp_path, name)
    assert after["status"] == "none_near" and after["summary"]["supported"] == 0
    # Both days' detections at that place go, the older one that no path passed too.
    assert after["summary"]["heat_sources"] == before["summary"]["detections"] >= 1
    if command == "day":
        (entry,) = index(tmp_path)["days"]
        assert entry["heat_sources"] == after["summary"]["heat_sources"]


def test_resume_rebuilds_after_a_catalogue_change(monkeypatch, tmp_path, capsys):
    Providers(monkeypatch)
    args = ("range", "2026-10-01", "2026-10-01")
    assert run(tmp_path, *args) == 0
    for points in ([(30.0, 76.0)], [(30.0, 76.1)]):
        use_catalogue(monkeypatch, *points)
        capsys.readouterr()
        assert run(tmp_path, *args) == 0
        assert "rebuilding: the heat source check has changed" in capsys.readouterr().out
        assert run(tmp_path, *args) == 0
        assert "2026-10-01 kept" in capsys.readouterr().out
    # A catalogue that no longer applies to the date.
    use_catalogue(monkeypatch, start=date(2026, 11, 1))
    assert run(tmp_path, *args) == 0
    assert "the heat source check has changed" in capsys.readouterr().out
    assert load(tmp_path, "2026-10-01")["heat_source_check"] is None


def test_compare_keeps_all_detections(recorded, monkeypatch, capsys):
    fire = next(iter(raw_fires()))
    use_catalogue(monkeypatch, fire[:2], start=date(2024, 10, 1))
    assert build_v2.main(["compare", "2024-11-13", "--fixture", str(recorded)]) == 0
    assert json.loads(capsys.readouterr().out)["detections"] == 763
