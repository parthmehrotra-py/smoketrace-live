"""Relative influence of fire detections on the air arriving at the target."""

import math
from dataclasses import dataclass
from datetime import timedelta

from . import districts
from .plume import haversine_km
from .trajectory import interpolate, trace_ensemble

LOOKBACK = timedelta(hours=48)
OFFSET_HOURS = (-3, -2, -1, 0, 1, 2, 3)
MIN_SIGMA_KM = 10.0
SIGMA_FRACTION = 0.10
PASS_SIGMAS = 2.0
MIN_MIXING_M = 100.0
AREA_MODEL_SHARE = 0.05
MIN_AGREEING_MODELS = 2


@dataclass(frozen=True)
class FireInfluence:
    id: str
    district: tuple | None
    frp_mw: float
    influence: float
    share: float
    model_influence: dict
    models_passing: tuple
    supported: bool
    closest_km: float | None
    closest_lag_h: float | None


@dataclass(frozen=True)
class Area:
    district: tuple | None
    influence: float
    share: float
    detection_count: int
    supported_count: int
    models_agreeing: tuple
    top_fire_share: float
    sensitive: bool
    fire_ids: tuple


@dataclass(frozen=True)
class InfluenceResult:
    status: str
    areas: tuple
    unlocated: Area | None
    fires: tuple
    paths: tuple
    mixing_height_filled: tuple
    ignored_future: int
    ignored_old: int


def _validate(fire):
    if fire["acquired_at"].utcoffset() is None:
        raise ValueError("Fire time must be timezone-aware")
    if not (math.isfinite(fire["frp_mw"]) and fire["frp_mw"] >= 0):
        raise ValueError("Fire radiative power must be finite and not negative")
    if not (math.isfinite(fire["lat"]) and math.isfinite(fire["lon"])):
        raise ValueError("Fire position must be finite")


def _mixing_heights(ensemble, models, fire):
    """Mixing height in metres per model at the fire's position and detection time."""
    known = {}
    for key, grid in ensemble.grids.items():
        if grid.mixing_height_m is not None:
            hour = (fire["acquired_at"] - grid.hours[0]) / timedelta(hours=1)
            (known[key],) = interpolate((grid.mixing_height_m,), hour, fire["lat"], fire["lon"])
    fill = math.fsum(known.values()) / len(known)
    return {key: max(MIN_MIXING_M, known.get(key, fill)) for key in models}


def _score_fire(fire, lag, paths_by_model, heights):
    """Return (influence per model, models passing, closest km, its path lag).

    The path is sampled at lag - tau hours for each offset tau. Offsets outside the 0-48 h
    trace are not sampled, so the mean is over the others. A sample inside 0-48 h but after
    the path has left the wind grid counts as zero contribution, not as missing.
    """
    lat, lon = fire["lat"], fire["lon"]
    hours = [lag - tau for tau in OFFSET_HOURS if 0 <= lag - tau <= LOOKBACK / timedelta(hours=1)]
    influence, passing, closest = {}, [], None
    for model, paths in paths_by_model.items():
        height, path_means, passes = heights[model], [], False
        for path in paths:
            total = 0.0
            for hour in hours:
                n = math.floor(hour * 60 / path.step_minutes + 0.5)
                if n >= len(path.lats):
                    continue
                distance = haversine_km(lat, lon, path.lats[n], path.lons[n])
                sigma = max(MIN_SIGMA_KM, SIGMA_FRACTION * path.distance_km[n])
                passes = passes or distance <= PASS_SIGMAS * sigma
                total += math.exp(-distance ** 2 / (2 * sigma ** 2)) / (
                    2 * math.pi * sigma ** 2 * height
                )
                sample = (distance, n * path.step_minutes / 60)
                if closest is None or sample < closest:
                    closest = sample
            path_means.append(total / len(hours))
        influence[model] = fire["frp_mw"] * math.fsum(path_means) / len(path_means)
        if passes:
            passing.append(model)
    return influence, tuple(passing), *(closest or (None, None))


def _totals(fires, models):
    by_model = {m: math.fsum(f.model_influence[m] for f in fires) for m in models}
    return by_model, math.fsum(f.influence for f in fires)


def _standing(members, totals, models):
    """An area's (influence, share of all influence, models agreeing) against the given totals.

    A model agrees when one of its paths passes a fire here and the area holds enough of its
    influence. Share alone is not enough: a model that passes nothing still has tiny remainders.
    """
    by_model, overall = totals
    own, influence = _totals(members, models)
    passing = {m for fire in members for m in fire.models_passing}
    agreeing = tuple(
        m for m in models if m in passing and own[m] > 0 and own[m] >= AREA_MODEL_SHARE * by_model[m]
    )
    return influence, influence / overall if overall else 0.0, agreeing


def _area(district, members, totals, models, totals_without):
    """totals_without maps each member's position to the totals with that detection removed."""
    influence, share, agreeing = _standing(members, totals, models)
    sensitive = False
    for position in range(len(members)):
        rest = members[:position] + members[position + 1:]
        _, share_without, agreeing_without = _standing(rest, totals_without[position], models)
        if (len(agreeing) >= MIN_AGREEING_MODELS > len(agreeing_without)
                or share >= AREA_MODEL_SHARE > share_without):
            sensitive = True
            break
    # members are ordered strongest first.
    return Area(
        district, influence, share, len(members), sum(f.supported for f in members), agreeing,
        members[0].influence / influence if influence else 0.0, sensitive,
        tuple(f.id for f in members),
    )


def score_fires(ensemble, fires, *, paths=None):
    """Score fires (dicts with id, lat, lon, frp_mw, acquired_at) against the ensemble's paths.

    Only fires in (target - 48 h, target] count. Each model has equal weight, then each of
    its paths. closest_lag_h is how long before the target the air was at its closest point.
    """
    target = ensemble.target_at
    if paths is None:
        paths = trace_ensemble(ensemble)
    paths_by_model = {key: [p for p in paths if p.model == key] for key in ensemble.grids}
    paths_by_model = {key: group for key, group in paths_by_model.items() if group}
    models = tuple(paths_by_model)
    if all(grid.mixing_height_m is None for grid in ensemble.grids.values()):
        raise ValueError("No model provides a mixing height")

    current, future, old = [], 0, 0
    for fire in fires:
        _validate(fire)
        if fire["acquired_at"] > target:
            future += 1
        elif fire["acquired_at"] <= target - LOOKBACK:
            old += 1
        else:
            current.append(fire)

    scored = []
    for fire in current:
        lag = (target - fire["acquired_at"]) / timedelta(hours=1)
        heights = _mixing_heights(ensemble, models, fire)
        by_model, passing, closest_km, closest_lag = _score_fire(fire, lag, paths_by_model, heights)
        influence = math.fsum(by_model.values()) / len(models)
        scored.append((fire, influence, by_model, passing, closest_km, closest_lag))
    scored.sort(key=lambda s: (
        -s[1], str(s[0]["id"]), s[0]["acquired_at"], s[0]["lat"], s[0]["lon"],
    ))
    overall = math.fsum(s[1] for s in scored)
    results = tuple(
        FireInfluence(
            fire["id"], districts.locate(fire["lat"], fire["lon"]), fire["frp_mw"], influence,
            influence / overall if overall else 0.0, by_model, passing,
            len(passing) >= MIN_AGREEING_MODELS, closest_km, closest_lag,
        )
        for fire, influence, by_model, passing, closest_km, closest_lag in scored
    )

    groups, without = {}, {}
    for position, fire in enumerate(results):
        groups.setdefault(fire.district, []).append(fire)
        # Summed afresh: subtracting from the total would leave float remainders.
        without.setdefault(fire.district, []).append(
            _totals(results[:position] + results[position + 1:], models)
        )
    totals = _totals(results, models)
    areas = {
        key: _area(key, members, totals, models, without[key]) for key, members in groups.items()
    }
    unlocated = areas.pop(None, None)
    ranked = tuple(sorted(areas.values(), key=lambda a: (
        -len(a.models_agreeing), -a.influence, a.district[1], a.district[0],
    )))
    if not any(f.models_passing for f in results):
        status = "none_near"
    elif any(len(a.models_agreeing) >= MIN_AGREEING_MODELS for a in ranked):
        status = "agree"
    else:
        status = "disagree"
    filled = tuple(m for m in models if ensemble.grids[m].mixing_height_m is None)
    return InfluenceResult(status, ranked, unlocated, results, tuple(paths), filled, future, old)
