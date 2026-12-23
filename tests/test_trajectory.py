import gzip
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.app.config import LIVE_TARGET
from backend.app.models import trajectory
from backend.app.models.plume import haversine_km
from backend.app.services import wind_grid

FIXTURES = Path(__file__).parent / "fixtures" / "wind_grid"
TARGET = datetime(2024, 11, 13, 9, tzinfo=timezone.utc)
HOURS = tuple(TARGET - timedelta(hours=back) for back in range(48, -1, -1))
MODELS = {model.key: model for model in wind_grid.HISTORICAL_MODELS + wind_grid.LIVE_MODELS}


def make_grid(u=0.0, v=0.0, u100=None, v100=None, mixing=500.0, model="era5"):
    """u, v and mixing are numbers or functions of (hour index, lat, lon)."""
    def table(value):
        if value is None:
            return None
        return tuple(
            tuple(value(h, lat, lon) if callable(value) else value
                  for lat, lon in wind_grid.GRID_NODES)
            for h in range(49)
        )

    return wind_grid.WindGrid(
        model, HOURS, table(u), table(v), table(u if u100 is None else u100),
        table(v if v100 is None else v100), table(mixing), 0.0,
    )


def recorded(key):
    body = gzip.decompress((FIXTURES / f"{key}.json.gz").read_bytes())
    return wind_grid.parse_grid(body, MODELS[key], TARGET)


@pytest.mark.parametrize(("u", "v"), [(2, 0), (-1, 0), (0, 1.5), (0, -1.5), (1.5, 1), (-1, -1.2)])
def test_uniform_wind_matches_the_exact_answer(u, v):
    path = trajectory.trace(make_grid(u, v), 1.0)
    lat0, lon0 = LIVE_TARGET
    assert path.hours_inside == 48 and len(path.lats) == 193
    for n in (4, 96, 192):
        seconds = n * 900
        lat = lat0 - v * seconds / 111_200
        if v:
            # Longitude is the integral of u / cos(latitude) along the path.
            def mercator(degrees):
                return math.asinh(math.tan(math.radians(degrees)))

            lon = lon0 + u / v * math.degrees(mercator(lat) - mercator(lat0))
        else:
            lon = lon0 - u * seconds / (111_200 * math.cos(math.radians(lat0)))
        assert path.lats[n] == pytest.approx(lat, abs=1e-9)
        assert path.lons[n] == pytest.approx(lon, abs=1e-5)
        assert path.distance_km[n] == pytest.approx(math.hypot(u, v) * seconds / 1000)


@pytest.mark.parametrize("key", ["era5", "gfs", "icon", "ecmwf"])
def test_back_then_forward_returns_in_recorded_wind(key):
    grid = recorded(key)
    for level in trajectory.LEVEL_WEIGHTS:
        for rotation in trajectory.ROTATIONS_DEG:
            for factor in trajectory.SPEED_FACTORS:
                path = trajectory.trace(grid, level, rotation, factor)
                lat, lon = path.lats[-1], path.lons[-1]
                steps = len(path.lats) - 1
                for n in range(steps):
                    lat, lon, _ = trajectory.step(
                        grid, 48 - (steps - n) * 0.25, lat, lon, 0.25, level, rotation, factor,
                    )
                assert path.distance_km[-1] > 0
                assert haversine_km(lat, lon, *LIVE_TARGET) <= 0.01 * path.distance_km[-1]


@pytest.mark.parametrize("key", ["era5", "gfs", "icon", "ecmwf"])
def test_fifteen_and_five_minute_steps_agree(key):
    grid = recorded(key)
    coarse = trajectory.trace(grid, 1.0)
    fine = trajectory.trace(grid, 1.0, step_minutes=5)
    hours = int(min(coarse.hours_inside, fine.hours_inside))
    assert hours >= 12
    for hour in range(1, hours + 1):
        apart = haversine_km(
            coarse.lats[hour * 4], coarse.lons[hour * 4], fine.lats[hour * 12], fine.lons[hour * 12],
        )
        assert apart <= 0.005 * coarse.distance_km[hour * 4]


def test_calm_wind_stays_put():
    path = trajectory.trace(make_grid(), 0.5)
    assert set(zip(path.lats, path.lons)) == {LIVE_TARGET}
    assert set(path.distance_km) == {0}


def test_interpolation_is_exact_for_a_linear_field():
    def field(hour, lat, lon):
        return 3 + 0.5 * hour - 2 * lat + 0.25 * lon

    table = make_grid(field).u10
    for hour, lat, lon in ((0, 26, 72), (48, 34, 80), (17.3, 28.61, 77.2), (47.9, 33.99, 79.99)):
        assert trajectory.interpolate((table,), hour, lat, lon)[0] == pytest.approx(
            field(hour, lat, lon)
        )
    for hour, lat, lon in ((-0.1, 28, 77), (48.1, 28, 77), (1, 25.9, 77), (1, 28, 80.1)):
        with pytest.raises(ValueError):
            trajectory.interpolate((table,), hour, lat, lon)


def test_levels_rotation_and_speed_factor():
    grid = make_grid(1.0, 0.0, u100=2.0)
    lat0, lon0 = LIVE_TARGET
    half, upper = trajectory.trace(grid, 0.5), trajectory.trace(grid, 1.0)
    assert half.distance_km[-1] == pytest.approx(1.5 * 3.6 * 48)
    assert upper.distance_km[-1] == pytest.approx(2 * 3.6 * 48)
    assert trajectory.trace(grid, 1.0, speed_factor=0.7).distance_km[-1] == pytest.approx(
        0.7 * upper.distance_km[-1]
    )
    # Eastward motion turned anticlockwise gains a northward part, so it came from the south.
    turned = trajectory.trace(grid, 1.0, 30)
    assert turned.lats[4] < lat0 and turned.lons[4] < lon0
    assert trajectory.trace(grid, 1.0, -30).lats[4] > lat0


def test_level_blend_applies_to_the_northward_wind_too():
    path = trajectory.trace(make_grid(0.0, 1.0, v100=2.0), 0.5)
    assert path.lats[4] == pytest.approx(LIVE_TARGET[0] - 1.5 * 3.6 / 111.2)
    assert path.distance_km[4] == pytest.approx(1.5 * 3.6)


def test_step_stops_when_only_the_first_guess_leaves_the_grid():
    grid = make_grid(lambda hour, lat, lon: 30.0 if hour == 48 else 0.0)
    # The first guess is about 1.1 degrees west; the averaged step would be half that.
    assert trajectory.step(grid, 48, 28.6, 72.8, -1.0, 1.0) is None
    assert trajectory.step(grid, 48, 28.6, 73.2, -1.0, 1.0) is not None


def test_path_stops_where_it_leaves_the_grid():
    grid = make_grid(30.0, 0.0)
    path = trajectory.trace(grid, 1.0)
    km_per_step = 30 * 0.9
    degrees = km_per_step / (111.2 * math.cos(math.radians(LIVE_TARGET[0])))
    steps = int((LIVE_TARGET[1] - 72) / degrees)
    assert len(path.lats) == len(path.lons) == len(path.distance_km) == steps + 1
    assert path.hours_inside == steps / 4
    assert 72 <= path.lons[-1] < 72 + degrees


def test_ensemble_has_eighteen_paths_per_model():
    ensemble = wind_grid.WindEnsemble(
        TARGET, {key: make_grid(model=key) for key in ("era5", "gfs")}, {},
    )
    paths = trajectory.trace_ensemble(ensemble)
    settings = {(p.model, p.level_weight, p.rotation_deg, p.speed_factor) for p in paths}
    assert len(paths) == len(settings) == 36
    assert {p.rotation_deg for p in paths} == {-30, 0, 30}
    assert {p.speed_factor for p in paths} == {0.7, 1.0, 1.3}
    assert {p.level_weight for p in paths} == {0.5, 1.0}
    late = wind_grid.WindEnsemble(TARGET + timedelta(hours=1), ensemble.grids, {})
    with pytest.raises(ValueError, match="target"):
        trajectory.trace_ensemble(late)
