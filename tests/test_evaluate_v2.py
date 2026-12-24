import gzip
import json
import math
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from backend.app.models import influence
from backend.app.services import wind_grid
from scripts import evaluate_v2 as ev

UTC = timezone.utc
DAY = date(2025, 10, 3)


def _hours(day, count, value=lambda n: 10.0 + n, sensor=1):
    start = datetime(day.year, day.month, day.day, tzinfo=UTC) - timedelta(hours=3)
    return [(sensor, start + timedelta(hours=n), value(n)) for n in range(count)]


def _pm_file(number, rows):
    """rows are (sensor, time text, value text, unit)."""
    lines = ['"location_id","sensors_id","location","datetime","lat","lon","parameter","units","value"']
    lines += [
        f'{number},{sensor},"A, Delhi","{when}",28.6,77.2,"pm25","{unit}",{value}'
        for sensor, when, value, unit in rows
    ]
    return gzip.compress("\n".join(lines).encode(), mtime=0)


def test_readings_reject_bad_values():
    values = ["0", "-1", "1500", "1500.1", "nan", "", "5"]
    rows = [(1, f"2025-10-03T0{n}:00:00+05:30", v, "µg/m³") for n, v in enumerate(values)]
    rows.append((1, "2025-10-03T08:00:00+05:30", "5", "ppm"))
    readings, rejected = ev.parse_readings(_pm_file(7, rows), 7)
    assert [value for _, _, value in readings] == [1500.0, 5.0]
    assert rejected == 6
    assert readings[0][1] == datetime(2025, 10, 2, 20, 30, tzinfo=UTC)
    with pytest.raises(ValueError):
        ev.parse_readings(_pm_file(7, rows), 8)


def test_station_day_needs_18_hours_that_differ():
    assert DAY not in ev.station_days(_hours(DAY, 17), [DAY])
    assert ev.station_days(_hours(DAY, 18), [DAY])[DAY] == 18.5
    assert DAY not in ev.station_days(_hours(DAY, 24, value=lambda n: 4.0), [DAY])
    # Several readings in one hour give one hour, their mean.
    doubled = _hours(DAY, 18) + _hours(DAY, 18, value=lambda n: 12.0 + n)
    assert ev.station_days(doubled, [DAY])[DAY] == 19.5


def test_window_edges():
    opening = datetime(2025, 10, 2, 21, tzinfo=UTC)
    base = [(1, opening + timedelta(hours=n), 10.0 + n) for n in range(1, 18)]
    inside = base + [(1, opening, 10.0)]
    early = base + [(1, opening - timedelta(seconds=1), 10.0)]
    late = base + [(1, opening + timedelta(hours=24), 10.0)]
    assert DAY in ev.station_days(inside, [DAY])
    assert DAY not in ev.station_days(early, [DAY])
    assert DAY not in ev.station_days(late, [DAY])


def test_sensor_with_most_valid_hours_is_used():
    readings = _hours(DAY, 18, value=lambda n: 1.0 + n) + _hours(DAY, 24, sensor=2)
    assert ev.station_days(readings, [DAY])[DAY] == 21.5
    before = _hours(DAY - timedelta(days=1), 24)
    assert set(ev.station_days(before, [DAY])) == {DAY - timedelta(days=1)}


def test_80_percent_rule_median_and_ten_stations():
    days = [DAY + timedelta(days=n) for n in range(10)]
    stations = {s: {d: float(s) for d in days} for s in range(1, 11)}
    stations[11] = {d: 1000.0 for d in days[:8]}  # 8 of 10 is enough
    stations[12] = {d: 1000.0 for d in days[:7]}
    values, valid = ev.delhi_values(stations, days)
    assert valid == list(range(1, 12))
    assert values[days[0]] == 6.0 and values[days[9]] == 5.5
    for station in (1, 2):
        del stations[station][days[9]]
    values, _ = ev.delhi_values(stations, days)
    assert days[9] not in values and days[8] in values
    assert days[0] - timedelta(days=1) not in values


def test_fire_window_is_open_at_the_start():
    target = datetime(2025, 10, 3, 9, tzinfo=UTC)
    fires = [{"acquired_at": (target - timedelta(hours=h)).isoformat()} for h in (48, 47, 0, -1)]
    assert ev.window(fires, target) == fires[1:3]


def test_spearman_with_ties():
    assert ev.ranks([3, 1, 3, 2]).tolist() == [3.5, 1, 3.5, 2]
    # Ranks 1, 2.5, 2.5, 4 against 1, 2, 3, 4: 4.5 / sqrt(4.5 * 5).
    assert ev.spearman([1, 2, 2, 3], [10, 20, 30, 40]) == pytest.approx(math.sqrt(0.9))
    assert math.isnan(ev.spearman([1, 1, 1], [1, 2, 3]))


def test_partial_removes_a_correlation_due_to_a_control():
    rng = np.random.default_rng(1)
    control = rng.permutation(1000).astype(float)
    other = rng.permutation(1000).astype(float)
    x, y = control + 40 * rng.standard_normal(1000), control + 40 * rng.standard_normal(1000)
    assert ev.spearman(x, y) > 0.5
    assert abs(ev.partial_spearman(x, y, [control, other])[0]) < 0.1
    assert ev.partial_spearman(control, control, [control, other])[0] != 1
    assert math.isnan(ev.partial_spearman(control, y, [control, other])[0])


def test_bootstrap_is_deterministic_and_made_of_blocks():
    index = ev.block_indices(20, resamples=50)
    assert index.shape == (50, 20)
    assert np.array_equal(index, ev.block_indices(20, resamples=50))
    for start in (0, 7):
        assert (np.diff(index[:, start:start + 7]) == 1).all()
    assert (np.diff(index[:, 14:]) == 1).all()
    assert index.min() == 0 and index.max() == 19
    with pytest.raises(ValueError):
        ev.block_indices(6)


def test_wording():
    def season(low, high):
        interval = {"low": low, "high": high}
        return {"test1_spearman": {"v2_influence": interval},
                "test2_v2_minus_total_frp": interval, "test3_partial_v2": interval}

    assert ev.verdicts({"2025": season(0.1, 0.5), "2026": season(0.2, 0.4)})["test1"] == (
        "v2 rises and falls with PM2.5")
    text = ev.verdicts({"2025": season(0.1, 0.5), "2026": season(-0.4, -0.1)})["test2"]
    assert text == "not shown: v2 does better than total FRP; v2 did worse in 2026"


def test_settings_are_restored_after_an_error():
    before = influence.SIGMA_FRACTION, influence.OFFSET_HOURS
    with pytest.raises(RuntimeError), ev.settings(0.05, 6):
        assert influence.SIGMA_FRACTION == 0.05 and len(influence.OFFSET_HOURS) == 13
        raise RuntimeError
    assert (influence.SIGMA_FRACTION, influence.OFFSET_HOURS) == before


def _wind_body(model, first, last, speed=3.0):
    start = datetime(first.year, first.month, first.day, tzinfo=UTC) - timedelta(days=2)
    times = [start + timedelta(hours=n) for n in range(24 * ((last - start.date()).days + 1))]
    hourly = {"time": [t.strftime("%Y-%m-%dT%H:%M") for t in times]}
    units = {"time": "iso8601"}
    for level in ("10m", "100m"):
        # From the northwest, so paths run back towards Punjab.
        hourly[f"wind_speed_{level}"] = [speed + t.day % 5 / 2 for t in times]
        hourly[f"wind_direction_{level}"] = [300 + t.day % 7 for t in times]
        units[f"wind_speed_{level}"], units[f"wind_direction_{level}"] = "m/s", "°"
    if model.has_mixing_height:
        hourly["boundary_layer_height"] = [500 + 20 * (t.day % 9) for t in times]
        units["boundary_layer_height"] = "m"
    return json.dumps([
        {"latitude": lat, "longitude": lon, "utc_offset_seconds": 0,
         "hourly_units": units, "hourly": hourly}
        for lat, lon in wind_grid.GRID_NODES
    ]).encode()


def _ensemble(speed):
    target = datetime(2025, 10, 5, 9, tzinfo=UTC)
    models = wind_grid.HISTORICAL_MODELS
    return wind_grid.parse_ensemble(models, target, {
        m.key: _wind_body(m, target.date(), target.date(), speed) for m in models
    })


def test_stagnation_is_higher_in_still_air():
    assert ev.stagnation(_ensemble(1.0)) > ev.stagnation(_ensemble(6.0))
    assert ev.stagnation(_ensemble(1.0)) < 0


def test_day_scores_match_the_model():
    ensemble = _ensemble(3.0)
    fire = {"id": "a", "lat": 29.9, "lon": 74.6, "frp": 10.0,
            "confidence": "n", "acquired_at": "2025-10-04T13:00:00Z", "acq_time_hours": 8000.0}
    row, same = ev.score_day((ensemble, [fire]))
    result = influence.score_fires(ensemble, ev.model_inputs([fire]))
    by_model = result.fires[0].model_influence
    assert row["v2_influence"] == pytest.approx(sum(by_model.values()) / 3) and row["v2_influence"] > 0
    assert row["era5_only"] == pytest.approx(by_model["era5"])
    assert row["icon_only"] == pytest.approx(by_model["icon"])
    assert row["spread_5pct"] != row["v2_influence"] != row["hours_6"]
    assert set(same) == set(ev.VARIANTS)
    empty, _ = ev.score_day((ensemble, []))
    assert empty["v2_influence"] == 0 == empty["v1_total"]


def test_catalogue_mismatch_is_an_error():
    with pytest.raises(ValueError):
        ev.check_catalogue([], 0)


@pytest.fixture
def cache(tmp_path, monkeypatch):
    listed = tmp_path / "stations.json"
    listed.write_text(json.dumps({"stations": [{"id": n} for n in range(1, 11)]}))
    monkeypatch.setattr(ev, "STATIONS_FILE", listed)
    monkeypatch.setattr(ev, "SEASON", ((10, 3), (10, 12)))
    monkeypatch.setattr(ev, "RESAMPLES", 40)
    monkeypatch.setattr(ev, "check_catalogue", lambda points, count: None)
    root = tmp_path / "cache"
    inputs = []

    def save(name, body):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(body)
        inputs.append(name)

    header = "latitude,longitude,acq_date,acq_time,satellite,instrument,confidence,frp"
    for year, product in ev.PRODUCTS.items():
        lines = [header] + [
            f"29.{n:02d},76.{n:02d},{year}-10-{n:02d},0800,N20,VIIRS,n,{n * n % 17 + 1}"
            for n in range(1, 13)
        ]
        save(f"fires/{product}_{year}-10-01_5.csv", "\n".join(lines).encode())
        for number in range(1, 11):
            rows = []
            for offset in range(13):
                day = date(year, 10, 1) + timedelta(days=offset)
                rows += [
                    (number, f"{day}T{hour:02d}:30:00+05:30", str(40 + offset * 7 % 11 + hour), "µg/m³")
                    for hour in range(24)
                ]
            save(f"pm25/{number}/location-{number}-{year}1001.csv.gz", _pm_file(number, rows))
    for name, model, group in ev.wind_blocks():
        save(name, gzip.compress(_wind_body(model, group[0].date(), group[-1].date()), mtime=0))
    ev.write_manifest(root, inputs, [])
    return root


def test_two_runs_are_identical_and_hold_no_readings(cache, tmp_path):
    ev.run(cache, tmp_path / "a", workers=1)
    ev.run(cache, tmp_path / "b", workers=1)
    for name in ("report.json", "daily.csv"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
    report = json.loads((tmp_path / "a/report.json").read_bytes())
    assert report["seasons"]["2025"]["coverage"]["linked_days"] == 10
    text = json.dumps(report)
    header, *rows = (tmp_path / "a/daily.csv").read_text().splitlines()
    assert len(rows) == 20
    for row in rows:
        day = dict(zip(header.split(","), row.split(","), strict=True))
        assert day["date"] not in text
        assert day["pm25"] not in text and day["v2_influence"] not in text


@pytest.mark.parametrize("change", ["edit", "extra", "remove"])
def test_tampered_inputs_are_refused(cache, tmp_path, change):
    path = next((cache / "fires").iterdir())
    if change == "edit":
        path.write_bytes(path.read_bytes() + b"\n")
    elif change == "extra":
        (cache / "fires/more.csv").write_bytes(b"")
    else:
        path.unlink()
    with pytest.raises(ValueError):
        ev.run(cache, tmp_path / "out", workers=1)
    assert not (tmp_path / "out").exists()
