import math
from dataclasses import replace
from datetime import timedelta

import pytest

from backend.app.config import LIVE_TARGET
from backend.app.models import districts, influence, trajectory
from backend.app.models.plume import haversine_km
from backend.app.services import wind_grid

from tests.test_trajectory import TARGET, make_grid

LAT, LON = LIVE_TARGET


def ensemble(**grids):
    return wind_grid.WindEnsemble(
        TARGET, {key: replace(grid, model=key) for key, grid in grids.items()}, {},
    )


def calm(mixing=500.0):
    return make_grid(mixing=mixing)


def fire(name="a", lat=LAT, lon=LON, frp=10.0, lag=0.0):
    return {"id": name, "lat": lat, "lon": lon, "frp_mw": frp,
            "acquired_at": TARGET - timedelta(hours=lag)}


def path(grid, **changes):
    return replace(trajectory.trace(grid, 1.0), **changes)


def kernel(distance, sigma=10.0, height=500.0):
    return math.exp(-distance ** 2 / (2 * sigma ** 2)) / (2 * math.pi * sigma ** 2 * height)


def behind(lag, speed=10.0):
    """Where the air was when a steady eastward wind brings it to the target."""
    return LON - speed * 3.6 * lag / (111.2 * math.cos(math.radians(LAT)))


@pytest.fixture
def named_by_latitude(monkeypatch):
    """District chosen by a latitude nudge too small to matter to the kernel."""
    def locate(lat, lon):
        code = round((lat - LAT) * 1e6)
        if lat - LAT > 0.5:
            return ("IND", "north")
        return None if code == 9 else ("IND", f"area{code}")

    monkeypatch.setattr(districts, "locate", locate)


def at(code, name, frp, lag=0.0, lat=LAT):
    return fire(name, lat=lat + code * 1e-6, frp=frp, lag=lag)


def test_a_fire_on_delhi_at_lag_zero_by_hand():
    grids = ensemble(era5=calm())
    result = influence.score_fires(grids, [fire()], paths=[path(grids.grids["era5"])])
    (scored,) = result.fires
    assert scored.influence == pytest.approx(10 * kernel(0))
    assert scored.share == 1 and scored.district == ("IND", "Delhi")
    assert scored.models_passing == ("era5",) and not scored.supported
    assert (scored.closest_km, scored.closest_lag_h) == (0, 0)


def test_one_path_at_a_distance_by_hand():
    grids = ensemble(era5=make_grid(10.0))
    place = behind(10)
    result = influence.score_fires(
        grids, [fire(lon=place, lag=10)], paths=[path(grids.grids["era5"])],
    )
    expected = []
    for hour in range(7, 14):
        distance = haversine_km(LAT, place, LAT, behind(hour))
        expected.append(kernel(distance, sigma=max(10, 0.1 * 36 * hour)))
    (scored,) = result.fires
    assert scored.influence == pytest.approx(10 * sum(expected) / 7, rel=1e-6)
    assert scored.closest_km == pytest.approx(0, abs=1e-6)
    assert scored.closest_lag_h == 10


def test_right_place_at_the_wrong_time_scores_near_zero():
    grids = ensemble(era5=make_grid(10.0), gfs=make_grid(10.0))
    paths = [path(grid) for grid in grids.grids.values()]
    right, wrong = (
        influence.score_fires(grids, [fire(lon=behind(8), lag=lag)], paths=paths).fires[0]
        for lag in (8, 30)
    )
    assert wrong.influence < 1e-9 * right.influence
    assert right.supported and wrong.models_passing == ()


def test_samples_after_the_path_leaves_the_grid_count_as_zero():
    grids = ensemble(era5=make_grid(30.0))
    traced = path(grids.grids["era5"])
    assert 4 < traced.hours_inside < 6
    result = influence.score_fires(grids, [fire(lon=behind(4, 30), lag=6)], paths=[traced])
    inside = [hour for hour in range(3, 10) if hour <= traced.hours_inside]
    total = sum(
        kernel(haversine_km(LAT, behind(4, 30), LAT, behind(hour, 30)), sigma=max(10, 10.8 * hour))
        for hour in inside
    )
    assert result.fires[0].influence == pytest.approx(10 * total / 7, rel=1e-6)


def test_window_edges_are_counted_and_ignored():
    fires = [
        fire("future", lag=-0.001), fire("now", lag=0), fire("edge", lag=48),
        fire("inside", lag=47.999), fire("old", lag=49),
    ]
    result = influence.score_fires(ensemble(era5=calm(), gfs=calm()), fires)
    assert {f.id for f in result.fires} == {"now", "inside"}
    assert (result.ignored_future, result.ignored_old) == (1, 2)


@pytest.mark.parametrize("change", [
    {"acquired_at": TARGET.replace(tzinfo=None)}, {"frp_mw": -1.0}, {"frp_mw": float("nan")},
    {"frp_mw": float("inf")}, {"lat": float("nan")},
])
def test_bad_fires_are_rejected(change):
    with pytest.raises(ValueError):
        influence.score_fires(ensemble(era5=calm()), [{**fire(), **change}])


def test_no_fires_and_zero_power():
    grids = ensemble(era5=calm(), gfs=calm())
    empty = influence.score_fires(grids, [])
    assert (empty.status, empty.areas, empty.fires, empty.unlocated) == ("none_near", (), (), None)
    assert len(empty.paths) == 36
    zero = influence.score_fires(grids, [fire(frp=0.0)])
    (scored,), (area,) = zero.fires, zero.areas
    assert (scored.influence, scored.share, scored.supported) == (0, 0, True)
    assert (area.share, area.top_fire_share, area.models_agreeing, area.sensitive) == (0, 0, (), False)
    assert zero.status == "disagree"


def test_missing_mixing_height_is_filled_from_the_others_and_reported():
    fires = [fire()]
    filled = influence.score_fires(
        ensemble(era5=calm(400), gfs=calm(600), icon=calm(None)), fires,
    )
    explicit = influence.score_fires(
        ensemble(era5=calm(400), gfs=calm(600), icon=calm(500)), fires,
    )
    assert filled.mixing_height_filled == ("icon",) and explicit.mixing_height_filled == ()
    assert filled.fires[0].model_influence == pytest.approx(explicit.fires[0].model_influence)
    values = filled.fires[0].model_influence
    assert values["icon"] == pytest.approx(values["era5"] * 400 / 500)
    with pytest.raises(ValueError, match="mixing height"):
        influence.score_fires(ensemble(icon=calm(None)), fires)


def test_mixing_height_is_read_at_detection_time_and_has_a_floor():
    rising = calm(lambda hour, lat, lon: 10.0 * hour)
    for lag, height in ((0, 480), (10, 380), (45, 100)):
        grids = ensemble(era5=rising)
        scored = influence.score_fires(grids, [fire(lag=lag)], paths=[path(rising)]).fires[0]
        samples = len([tau for tau in range(-3, 4) if 0 <= lag - tau <= 48])
        assert samples >= 4
        assert scored.influence == pytest.approx(10 * kernel(0, height=height))


def test_models_count_equally_whatever_their_number_of_paths():
    grids = ensemble(era5=calm(), gfs=calm(1000))
    one, two = (path(grid) for grid in grids.grids.values())
    far = replace(one, lats=tuple(lat + 1 for lat in one.lats))
    scored = influence.score_fires(grids, [fire()], paths=[one, far, far, two]).fires[0]
    near_mean = (kernel(0) + 2 * kernel(haversine_km(LAT, LON, LAT + 1, LON))) / 3
    assert scored.influence == pytest.approx(10 * (near_mean + kernel(0, height=1000)) / 2)


def test_area_threshold_is_five_percent_of_each_model(named_by_latitude):
    for small, models in ((4.9, 0), (5.1, 2)):
        result = influence.score_fires(
            ensemble(era5=calm(), gfs=calm()), [at(1, "big", 100 - small), at(2, "small", small)],
        )
        area = {a.district[1]: a for a in result.areas}["area2"]
        assert len(area.models_agreeing) == models
        assert area.share == pytest.approx(small / 100, rel=1e-4)
        assert area.sensitive == (models == 2)


def test_sensitive_means_one_detection_carries_the_area(named_by_latitude):
    result = influence.score_fires(ensemble(era5=calm(), gfs=calm()), [
        at(1, "a1", 50), at(1, "a2", 50), at(2, "b1", 40), at(2, "b2", 0.1),
    ])
    areas = {a.district[1]: a for a in result.areas}
    assert not areas["area1"].sensitive and areas["area2"].sensitive
    assert areas["area1"].detection_count == areas["area1"].supported_count == 2
    assert areas["area1"].top_fire_share == pytest.approx(0.5, rel=1e-4)
    assert areas["area2"].fire_ids == ("b1", "b2")


def test_sensitive_checks_every_detection_not_only_the_strongest(monkeypatch):
    monkeypatch.setattr(districts, "locate", lambda lat, lon: ("IND", "one"))
    result = influence.score_fires(two_winds(), [
        fire("north", lat=north_of_target(3), frp=1000, lag=3), fire("delhi", frp=20),
    ])
    (area,) = result.areas
    assert [f.models_passing for f in result.fires] == [("gfs",), ("era5", "gfs")]
    assert area.fire_ids == ("north", "delhi")
    assert area.models_agreeing == ("era5", "gfs") and area.share == 1
    assert (area.detection_count, area.supported_count) == (2, 1)
    assert area.sensitive


def test_leave_one_out_recomputes_the_totals(named_by_latitude):
    # Without one 4.85 MW fire the area still holds 4.85 of 95.15 MW (5.1%), not of 100 (4.85%).
    result = influence.score_fires(ensemble(era5=calm(), gfs=calm()), [
        at(1, "a1", 4.85), at(1, "a2", 4.85), *(at(2, f"b{i}", 9.03) for i in range(10)),
    ])
    area = {a.district[1]: a for a in result.areas}["area1"]
    assert len(area.models_agreeing) == 2 and not area.sensitive


@pytest.mark.parametrize(("sigmas", "passes"), [(0.5, True), (1.9, True), (2.1, False), (2.9, False)])
def test_a_path_passes_a_fire_within_two_sigma(sigmas, passes):
    grids = ensemble(era5=calm())
    lat = LAT + math.degrees(sigmas * 10 / 6371)
    scored = influence.score_fires(grids, [fire(lat=lat)], paths=[path(grids.grids["era5"])]).fires[0]
    assert scored.closest_km == pytest.approx(sigmas * 10)
    assert bool(scored.models_passing) == passes


def test_positions_are_sampled_at_the_nearest_quarter_hour():
    grids = ensemble(era5=make_grid(10.0))
    place = behind(10.25)
    scored = influence.score_fires(
        grids, [fire(lon=place, lag=10.3)], paths=[path(grids.grids["era5"])],
    ).fires[0]
    expected = [
        kernel(haversine_km(LAT, place, LAT, behind(hour)), sigma=max(10, 3.6 * hour))
        for hour in (7.25 + offset for offset in range(7))
    ]
    assert scored.influence == pytest.approx(10 * sum(expected) / 7, rel=1e-6)
    assert scored.closest_lag_h == 10.25


def two_winds():
    """A calm model and one whose air came from the north."""
    return ensemble(era5=calm(), gfs=make_grid(0.0, -10.0))


def north_of_target(lag):
    return LAT + 10 * 3.6 * lag / 111.2


def test_areas_rank_by_agreement_before_influence(named_by_latitude):
    result = influence.score_fires(two_winds(), [
        at(1, "delhi", 100), at(2, "north", 9000, lag=3, lat=north_of_target(3)),
    ])
    first, second = result.areas
    assert (first.district[1], second.district[1]) == ("area1", "north")
    assert len(first.models_agreeing) == 2 and len(second.models_agreeing) == 1
    assert second.influence > 2 * first.influence and result.status == "agree"
    assert (second.detection_count, second.supported_count) == (1, 0)
    # One agreeing model, so only the loss of share can mark it.
    assert second.sensitive


def test_disagree_when_each_model_passes_a_different_area(named_by_latitude):
    result = influence.score_fires(two_winds(), [
        at(1, "here", 10, lag=10), at(2, "north", 10, lag=10, lat=north_of_target(10)),
    ])
    assert [f.models_passing for f in result.fires].count(()) == 0
    assert all(len(a.models_agreeing) == 1 for a in result.areas)
    assert not any(f.supported for f in result.fires)
    assert result.status == "disagree"


def test_a_model_that_passes_no_fire_in_an_area_does_not_agree(named_by_latitude):
    result = influence.score_fires(two_winds(), [at(2, "north", 10, lag=10, lat=north_of_target(10))])
    (area,), (scored,) = result.areas, result.fires
    assert scored.model_influence["era5"] > 0 and scored.models_passing == ("gfs",)
    assert area.models_agreeing == ("gfs",)
    assert result.status == "disagree"


def test_none_near_when_nothing_is_passed():
    result = influence.score_fires(ensemble(era5=calm(), gfs=calm()), [fire(lat=30.21, lon=74.95)])
    assert result.status == "none_near"
    assert result.fires[0].models_passing == ()


def test_unlocated_fires_are_kept_apart(named_by_latitude):
    result = influence.score_fires(
        ensemble(era5=calm(), gfs=calm()), [at(9, "sea", 90), at(1, "land", 10)],
    )
    assert [a.district for a in result.areas] == [("IND", "area1")]
    assert result.unlocated.district is None and result.unlocated.fire_ids == ("sea",)
    assert result.unlocated.share == pytest.approx(0.9, rel=1e-4)
    assert result.areas[0].share == pytest.approx(0.1, rel=1e-4)
    assert len(result.fires) == 2


def test_ties_are_ordered_the_same_for_any_input_order(named_by_latitude):
    grids = ensemble(era5=calm(), gfs=calm())
    fires = [fire(name, lat=LAT + code * 1e-6) for code, name in ((2, "c"), (1, "b"), (2, "a"))]
    fires += [fire("d", lat=LAT + 1e-6)]
    paths = trajectory.trace_ensemble(grids)
    results = [
        influence.score_fires(grids, order, paths=paths) for order in (fires, fires[::-1])
    ]
    assert results[0] == results[1]
    assert [a.district[1] for a in results[0].areas] == ["area1", "area2"]
