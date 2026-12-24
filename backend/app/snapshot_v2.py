"""Public snapshot v2: trajectory-ensemble fire areas, paths and wind for one target hour.

Rounding happens before the id is hashed, because the last float digits differ between
operating systems. Fire lat/lon 5 decimals, FRP 2, shares 9, top_fire_share 6, closest_km 1,
path points 4 and wind u/v 2. Counts and booleans come from the unrounded model. Fires and
areas are ordered by their rounded values, so the order can be checked from the file alone.
"""

import hashlib
import json
import math
import re
from datetime import date, datetime, timedelta, timezone

from .config import LIVE_BBOX, LIVE_TARGET, require_utc_hour
from .models import districts, heat_sources, influence, trajectory
from .models.plume import haversine_km
from .services import wind_grid
from .services.firms_client import WINDOW_PRODUCTS
from .snapshot import _between, _require, _utc, atomic_write, utc_text

SCHEMA_VERSION = 2
MODEL_VERSION = "trajectory-ensemble-3"
FIRST_TARGET = datetime(2020, 1, 1, tzinfo=timezone.utc)
MODES = ("latest", "archive")
DATASET_KINDS = ("observations", "fixture")
# 250 km in an hour is about 70 m/s, far beyond these winds.
MAX_HOURLY_KM = 250
WIND_FIELD_STEP_HOURS = 3
WIND_FIELD_LEVEL_WEIGHT = 0.5
CENTRAL = (0.5, 0, 1.0)  # level weight, rotation, speed factor

_COORD, _FRP, _SHARE, _TOP, _KM, _PATH, _WIND = 5, 2, 9, 6, 1, 4, 2
_PATH_EVERY = 60 // trajectory.STEP_MINUTES
_LOOKBACK_HOURS = wind_grid.HISTORY_HOURS

_TOP_KEYS = {
    "schema_version", "model_version", "code_sha", "mode", "dataset_kind", "target_at", "target", "generated_at",
    "status", "summary", "wind_models", "wind_failures", "mixing_height_filled", "fire_product",
    "firms_counts", "sources", "settings", "areas", "unlocated", "fires", "paths", "wind_field",
    "heat_source_check", "heat_sources", "snapshot_id",
}
_FIRE_KEYS = {
    "id", "lat", "lon", "frp_mw", "acquired_at", "district", "country", "share",
    "models_passing", "supported", "closest_km", "closest_lag_h",
}
_HEAT_KEYS = {"id", "lat", "lon", "frp_mw", "acquired_at", "district", "country"}
_CHECK_KEYS = {
    "radius_km", "min_dates", "min_span_days", "period_start", "period_end", "product",
    "reference_count", "points_sha256",
}
_GROUP_KEYS = {
    "share", "detection_count", "supported_count", "models_agreeing", "top_fire_share", "sensitive",
}
_PATH_KEYS = {"model", "level_weight", "rotation_deg", "speed_factor", "central", "points"}


def _round(value, digits):
    # Adding 0.0 turns -0.0 into 0.0, which would otherwise hash differently.
    return round(value, digits) + 0.0


def canonical(data):
    return json.dumps(
        data, allow_nan=False, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")


def snapshot_id(data):
    content = {k: v for k, v in data.items() if k not in ("snapshot_id", "generated_at")}
    return hashlib.sha256(canonical(content)).hexdigest()


def settings():
    return {
        "lookback_hours": _LOOKBACK_HOURS,
        "step_minutes": trajectory.STEP_MINUTES,
        "rotations_deg": list(trajectory.ROTATIONS_DEG),
        "speed_factors": list(trajectory.SPEED_FACTORS),
        "level_weights": list(trajectory.LEVEL_WEIGHTS),
        "offset_hours": list(influence.OFFSET_HOURS),
        "min_sigma_km": influence.MIN_SIGMA_KM,
        "sigma_fraction": influence.SIGMA_FRACTION,
        "pass_sigmas": influence.PASS_SIGMAS,
        "min_mixing_m": influence.MIN_MIXING_M,
        "area_model_share": influence.AREA_MODEL_SHARE,
        "min_agreeing_models": influence.MIN_AGREEING_MODELS,
    }


def sources(models, product):
    listed = [
        {"name": "NASA FIRMS", "credit": f"NASA LANCE FIRMS, {product}",
         "url": "https://firms.modaps.eosdis.nasa.gov/"},
        {"name": "Open-Meteo", "credit": "Weather data by Open-Meteo.com, CC BY 4.0",
         "url": "https://open-meteo.com/"},
    ]
    if "era5" in models:
        listed.append({
            "name": "Copernicus ERA5",
            "credit": "Contains modified Copernicus Climate Change Service information",
            "url": "https://doi.org/10.24381/cds.adbb2d47",
        })
    listed.append({
        "name": "geoBoundaries",
        "credit": "District boundaries from geoBoundaries; India under ODbL 1.0",
        "url": "https://www.geoboundaries.org/",
    })
    return listed


def heat_check(target_at):
    """What the file records about the heat source catalogue; None when it does not apply."""
    catalogue = heat_sources.load()
    if not catalogue.applies(target_at):
        return None
    return {
        **heat_sources.RULE,
        "period_start": catalogue.period_start.isoformat(),
        "period_end": catalogue.period_end.isoformat(),
        "product": catalogue.product, "reference_count": catalogue.reference_count,
        "points_sha256": hashlib.sha256(canonical(catalogue.points)).hexdigest(),
    }


def _heat_row(fire):
    country, name = districts.locate(fire["lat"], fire["lon"]) or (None, None)
    return {
        "id": fire["id"], "lat": _round(fire["lat"], _COORD), "lon": _round(fire["lon"], _COORD),
        "frp_mw": _round(fire["frp"], _FRP), "acquired_at": fire["acquired_at"],
        "district": name, "country": country,
    }


def _heat_order(row):
    return row["acquired_at"], row["id"]


def _fire_row(scored, fire):
    country, name = scored.district or (None, None)
    return {
        "id": scored.id, "lat": _round(fire["lat"], _COORD), "lon": _round(fire["lon"], _COORD),
        "frp_mw": _round(fire["frp"], _FRP), "acquired_at": fire["acquired_at"],
        "district": name, "country": country, "share": _round(scored.share, _SHARE),
        "models_passing": list(scored.models_passing), "supported": scored.supported,
        "closest_km": None if scored.closest_km is None else _round(scored.closest_km, _KM),
        "closest_lag_h": scored.closest_lag_h,
    }


def _group_row(area):
    return {
        "share": _round(area.share, _SHARE), "detection_count": area.detection_count,
        "supported_count": area.supported_count, "models_agreeing": list(area.models_agreeing),
        "top_fire_share": _round(area.top_fire_share, _TOP), "sensitive": area.sensitive,
    }


def _area_order(row):
    return -len(row["models_agreeing"]), -row["share"], row["district"], row["country"]


def _fire_order(row):
    return -row["share"], row["id"]


def _path_row(path):
    key = (path.level_weight, path.rotation_deg, path.speed_factor)
    return {
        "model": path.model, "level_weight": path.level_weight,
        "rotation_deg": path.rotation_deg, "speed_factor": path.speed_factor,
        "central": key == CENTRAL,
        # Index is hours before the target.
        "points": [
            [_round(lat, _PATH), _round(lon, _PATH)]
            for lat, lon in zip(path.lats[::_PATH_EVERY], path.lons[::_PATH_EVERY])
        ],
    }


def _wind_field(ensemble):
    """Mean of the models at the blend level, for drawing only."""
    grids = tuple(ensemble.grids.values())
    weight = WIND_FIELD_LEVEL_WEIGHT
    hours = range(0, _LOOKBACK_HOURS + 1, WIND_FIELD_STEP_HOURS)

    def frames(low, high):
        return [
            [
                _round(math.fsum(
                    (1 - weight) * getattr(g, low)[h][n] + weight * getattr(g, high)[h][n]
                    for g in grids
                ) / len(grids), _WIND)
                for n in range(len(wind_grid.GRID_NODES))
            ]
            for h in hours
        ]

    return {
        "level_weight": weight, "models": list(ensemble.grids),
        "times": [utc_text(grids[0].hours[h]) for h in hours],
        "lats": list(wind_grid.GRID_LATS), "lons": list(wind_grid.GRID_LONS),
        "u": frames("u10", "u100"), "v": frames("v10", "v100"),
    }


def model_inputs(fires):
    """Adapter fire records as the dicts score_fires takes."""
    return [
        {"id": f["id"], "lat": f["lat"], "lon": f["lon"], "frp_mw": f["frp"],
         "acquired_at": datetime.fromisoformat(f["acquired_at"])}
        for f in fires
    ]


def make_snapshot_v2(*, mode, dataset_kind, code_sha, generated_at, ensemble, batch):
    """batch is a FireBatch for the 48 h ending at the ensemble's target."""
    require_utc_hour(ensemble.target_at)
    check = heat_check(ensemble.target_at)
    kept, repeated = (batch.fires, []) if check is None else heat_sources.load().split(batch.fires)
    result = influence.score_fires(ensemble, model_inputs(kept))
    records = {f["id"]: f for f in kept}
    fires = sorted((_fire_row(s, records[s.id]) for s in result.fires), key=_fire_order)
    areas = sorted(
        ({"district": a.district[1], "country": a.district[0], **_group_row(a)} for a in result.areas),
        key=_area_order,
    )
    models = list(ensemble.grids)
    counts = batch.counts
    data = {
        "schema_version": SCHEMA_VERSION, "model_version": MODEL_VERSION, "code_sha": code_sha,
        "mode": mode, "dataset_kind": dataset_kind, "target_at": utc_text(ensemble.target_at),
        "target": {"lat": LIVE_TARGET[0], "lon": LIVE_TARGET[1]},
        "generated_at": utc_text(generated_at), "status": result.status,
        "summary": {
            "detections": len(fires), "supported": sum(f["supported"] for f in fires),
            "near_paths": sum(bool(f["models_passing"]) for f in fires), "areas": len(areas),
            "heat_sources": len(repeated),
        },
        "heat_source_check": check,
        "heat_sources": sorted(map(_heat_row, repeated), key=_heat_order),
        "wind_models": models, "wind_failures": dict(ensemble.failures),
        "mixing_height_filled": list(result.mixing_height_filled),
        "fire_product": batch.product,
        "firms_counts": {
            "received": counts.received, "accepted": counts.accepted,
            "duplicate": counts.duplicate, "excluded": counts.excluded,
            "invalid": sum(counts.invalid.values()),
        },
        "sources": sources(models, batch.product), "settings": settings(),
        "areas": areas,
        "unlocated": None if result.unlocated is None else _group_row(result.unlocated),
        "fires": fires,
        "paths": [_path_row(p) for p in result.paths],
        "wind_field": _wind_field(ensemble),
    }
    data["snapshot_id"] = snapshot_id(data)
    validate_snapshot_v2(data)
    return data


def _keys(value, expected, what):
    _require(isinstance(value, dict) and set(value) == expected, f"Invalid {what} keys")


def _list(value, what):
    _require(isinstance(value, list), f"Invalid {what} list")
    return value


def _count(value):
    _require(type(value) is int and value >= 0, "Invalid count")
    return value


def _subset(value, models, what):
    """A list of model names, in the order the file lists its models."""
    _require(isinstance(value, list) and value == [m for m in models if m in value],
             f"Invalid {what}")


def _check_models(data):
    models, failures = data["wind_models"], data["wind_failures"]
    _require(isinstance(failures, dict) and all(
        isinstance(code, str) and re.fullmatch(r"[a-z0-9_]+", code) for code in failures.values()
    ), "Invalid wind failures")
    _list(models, "wind model")
    _require(len(models) >= 2, "Too few wind models")
    allowed = [wind_grid.LIVE_MODELS]
    if data["mode"] == "archive":
        allowed.append(wind_grid.HISTORICAL_MODELS)
    for group in allowed:
        keys = [m.key for m in group]
        if (set(models) | set(failures) == set(keys) and not set(models) & set(failures)
                and models == [k for k in keys if k in models]):
            without = [m.key for m in group if m.key in models and not m.has_mixing_height]
            _require(data["mixing_height_filled"] == without, "Invalid mixing height fill")
            return models
    raise ValueError("Invalid wind model set")


def _check_detection(row, target, ids):
    """The fields a ranked fire and a repeated heat source share. ids holds those seen so far."""
    west, south, east, north = LIVE_BBOX
    _require(isinstance(row["id"], str) and bool(row["id"]) and row["id"] not in ids,
             "Invalid fire ID")
    ids.add(row["id"])
    _require(_between(row["lat"], south, north) and _between(row["lon"], west, east),
             "Fire outside region")
    _require(_between(row["frp_mw"], 0, math.inf), "Invalid FRP")
    acquired = _utc(row["acquired_at"])
    _require(target - timedelta(hours=_LOOKBACK_HOURS) < acquired <= target, "Fire outside window")
    place = row["district"], row["country"]
    _require(place == (None, None) or all(isinstance(v, str) and v for v in place),
             "Invalid district")


def _check_fires(data, models, target, ids):
    for fire in _list(data["fires"], "fire"):
        _keys(fire, _FIRE_KEYS, "fire")
        _check_detection(fire, target, ids)
        _require(_between(fire["share"], 0, 1), "Invalid fire share")
        _subset(fire["models_passing"], models, "passing models")
        _require(type(fire["supported"]) is bool and fire["supported"] == (
            len(fire["models_passing"]) >= influence.MIN_AGREEING_MODELS), "Invalid support flag")
        km, lag = fire["closest_km"], fire["closest_lag_h"]
        if km is None:
            _require(lag is None and not fire["models_passing"], "Invalid closest approach")
        else:
            _require(_between(km, 0, math.inf) and _between(lag, 0, _LOOKBACK_HOURS),
                     "Invalid closest approach")
    order = [_fire_order(f) for f in data["fires"]]
    _require(order == sorted(order), "Fires out of rank order")


def _check_heat_sources(data, target, ids):
    check, rows = data["heat_source_check"], _list(data["heat_sources"], "heat source")
    if check is None:
        _require(not rows, "Heat sources without a check")
        return
    _keys(check, _CHECK_KEYS, "heat source check")
    radius = check["radius_km"]
    _require(_between(radius, 0, math.inf) and radius > 0 and _count(check["min_dates"]) > 0,
             "Invalid heat source rule")
    _count(check["min_span_days"])
    _count(check["reference_count"])
    first, last = (date.fromisoformat(check[k]) for k in ("period_start", "period_end"))
    _require([first.isoformat(), last.isoformat()] == [check["period_start"], check["period_end"]]
             and first <= last and first <= target.date(), "Invalid heat source period")
    _require(check["product"] in WINDOW_PRODUCTS, "Invalid heat source product")
    _require(bool(re.fullmatch(r"[0-9a-f]{64}", check["points_sha256"])),
             "Invalid heat source checksum")
    for row in rows:
        _keys(row, _HEAT_KEYS, "heat source")
        _check_detection(row, target, ids)
    order = [_heat_order(row) for row in rows]
    _require(order == sorted(order), "Heat sources out of order")


def _check_group(row, members, models):
    _require(_count(row["detection_count"]) == len(members) > 0, "Area detection count mismatch")
    _require(_count(row["supported_count"]) == sum(f["supported"] for f in members),
             "Area supported count mismatch")
    _subset(row["models_agreeing"], models, "agreeing models")
    passing = {m for f in members for m in f["models_passing"]}
    _require(set(row["models_agreeing"]) <= passing, "Agreeing model passes no fire in the area")
    share, top = row["share"], row["top_fire_share"]
    _require(_between(share, 0, 1) and _between(top, 0, 1), "Invalid area share")
    half = 0.5 * 10 ** -_SHARE
    _require(abs(share - math.fsum(f["share"] for f in members)) <= half * (len(members) + 1) + 1e-12,
             "Area share does not match its fires")
    strongest = max(f["share"] for f in members)
    _require(abs(top * share - strongest) <= 0.5 * 10 ** -_TOP * share + 4 * half,
             "Top fire share mismatch")
    _require(type(row["sensitive"]) is bool, "Invalid sensitivity flag")


def _check_areas(data, models):
    groups = {}
    for fire in data["fires"]:
        groups.setdefault((fire["district"], fire["country"]), []).append(fire)
    unlocated = groups.pop((None, None), None)
    seen = set()
    for row in _list(data["areas"], "area"):
        _keys(row, _GROUP_KEYS | {"district", "country"}, "area")
        place = row["district"], row["country"]
        _require(place in groups and place not in seen, "Area does not match the fires")
        seen.add(place)
        _check_group(row, groups[place], models)
    _require(seen == set(groups), "Area missing")
    order = [_area_order(a) for a in data["areas"]]
    _require(order == sorted(order), "Areas out of rank order")
    if unlocated is None:
        _require(data["unlocated"] is None, "Unexpected unlocated group")
    else:
        _keys(data["unlocated"], _GROUP_KEYS, "unlocated")
        _check_group(data["unlocated"], unlocated, models)


def _check_summary(data):
    fires, areas = data["fires"], data["areas"]
    expected = {
        "detections": len(fires), "supported": sum(f["supported"] for f in fires),
        "near_paths": sum(bool(f["models_passing"]) for f in fires), "areas": len(areas),
        "heat_sources": len(data["heat_sources"]),
    }
    _keys(data["summary"], set(expected), "summary")
    _require(all(_count(data["summary"][k]) == v for k, v in expected.items()), "Summary mismatch")
    if not expected["near_paths"]:
        status = "none_near"
    elif any(len(a["models_agreeing"]) >= influence.MIN_AGREEING_MODELS for a in areas):
        status = "agree"
    else:
        status = "disagree"
    _require(data["status"] == status, "Inconsistent status")
    total = math.fsum(f["share"] for f in fires)
    # A passed fire with any power has influence, so shares cannot all be zero then. With none
    # passed they may be, when every distance is too large for the kernel.
    powered = any(f["models_passing"] and f["frp_mw"] > 0 for f in fires)
    _require((total == 0 and not powered)
             or abs(total - 1) <= 0.5 * 10 ** -_SHARE * len(fires) + 1e-9,
             "Fire shares do not total one")
    counts = data["firms_counts"]
    _keys(counts, {"received", "accepted", "duplicate", "excluded", "invalid"}, "FIRMS count")
    received, accepted, duplicate, excluded, invalid = (
        _count(counts[k]) for k in ("received", "accepted", "duplicate", "excluded", "invalid")
    )
    _require(invalid == 0 and accepted == len(fires) + len(data["heat_sources"])
             and received == accepted + duplicate + excluded, "Counts do not reconcile")


def _check_paths(data, models):
    expected = [
        (model, level, rotation, factor)
        for model in models
        for level in trajectory.LEVEL_WEIGHTS
        for rotation in trajectory.ROTATIONS_DEG
        for factor in trajectory.SPEED_FACTORS
    ]
    paths = _list(data["paths"], "path")
    _require(len(paths) == len(expected), "Wrong number of paths")
    start = [_round(LIVE_TARGET[0], _PATH), _round(LIVE_TARGET[1], _PATH)]
    for path, settings_ in zip(paths, expected):
        _keys(path, _PATH_KEYS, "path")
        _require((path["model"], path["level_weight"], path["rotation_deg"], path["speed_factor"])
                 == settings_, "Unexpected path settings")
        _require(path["central"] is (settings_[1:] == CENTRAL), "Invalid central path mark")
        points = _list(path["points"], "point")
        _require(1 <= len(points) <= _LOOKBACK_HOURS + 1 and points[0] == start,
                 "Invalid path length or start")
        for point in points:
            _require(isinstance(point, list) and len(point) == 2
                     and _between(point[0], wind_grid.GRID_LATS[0], wind_grid.GRID_LATS[-1])
                     and _between(point[1], wind_grid.GRID_LONS[0], wind_grid.GRID_LONS[-1]),
                     "Invalid path point")
        _require(all(haversine_km(*a, *b) <= MAX_HOURLY_KM for a, b in zip(points, points[1:])),
                 "Path jumps between hours")
        _require(not path["central"] or len(points) >= 2, "Central path is too short")


def _check_wind_field(data, models, target):
    field = data["wind_field"]
    _keys(field, {"level_weight", "models", "times", "lats", "lons", "u", "v"}, "wind field")
    _require(field["level_weight"] == WIND_FIELD_LEVEL_WEIGHT and field["models"] == models,
             "Invalid wind field settings")
    times = [
        utc_text(target - timedelta(hours=back))
        for back in range(_LOOKBACK_HOURS, -1, -WIND_FIELD_STEP_HOURS)
    ]
    _require(field["times"] == times, "Invalid wind field times")
    _require(field["lats"] == list(wind_grid.GRID_LATS)
             and field["lons"] == list(wind_grid.GRID_LONS), "Invalid wind field grid")
    for name in ("u", "v"):
        frames = _list(field[name], "wind frame")
        _require(len(frames) == len(times), "Wrong number of wind frames")
        for frame in frames:
            _require(isinstance(frame, list) and len(frame) == len(wind_grid.GRID_NODES)
                     and all(_between(value, -200, 200) for value in frame), "Invalid wind frame")


def validate_snapshot_v2(data):
    """Reject malformed or inconsistent serialized snapshots with ValueError."""
    try:
        _keys(data, _TOP_KEYS, "snapshot")
        _require(type(data["schema_version"]) is int and data["schema_version"] == SCHEMA_VERSION,
                 "Unsupported schema")
        _require(data["model_version"] == MODEL_VERSION, "Unsupported model version")
        _require(bool(re.fullmatch(r"[0-9a-f]{40}", data["code_sha"])), "Invalid source revision")
        _require(data["mode"] in MODES, "Invalid mode")
        _require(data["dataset_kind"] in DATASET_KINDS, "Invalid dataset kind")
        target, generated = _utc(data["target_at"]), _utc(data["generated_at"])
        require_utc_hour(target)
        _require(FIRST_TARGET <= target <= generated, "Inconsistent snapshot times")
        _require(data["target"] == {"lat": LIVE_TARGET[0], "lon": LIVE_TARGET[1]},
                 "Invalid target point")
        models = _check_models(data)
        product = data["fire_product"]
        _require(product in WINDOW_PRODUCTS, "Invalid fire product")
        _require(data["mode"] != "latest" or product.endswith("_NRT"), "Latest needs recent data")
        _require(data["sources"] == sources(models, product), "Invalid sources")
        _require(data["settings"] == settings(), "Settings do not match this model")
        ids = set()
        _check_fires(data, models, target, ids)
        _check_heat_sources(data, target, ids)
        _check_areas(data, models)
        _check_summary(data)
        _check_paths(data, models)
        _check_wind_field(data, models, target)
        _require(data["snapshot_id"] == snapshot_id(data), "Snapshot checksum mismatch")
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError) as error:
        raise ValueError("Invalid snapshot structure") from error


def write_snapshot_v2(data, output):
    """Validate the serialized bytes, then atomically replace the file."""
    content = canonical(data) + b"\n"
    validate_snapshot_v2(json.loads(content))
    atomic_write(content, output)
    return content
