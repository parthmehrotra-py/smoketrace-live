"""Compare v2 influence with measured Delhi PM2.5, by the rules in evaluation/PROTOCOL_V2.md."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import os
import re
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from time import monotonic, sleep

import numpy as np

from backend.app.config import LIVE_TARGET, REFERENCE_TIME
from backend.app.models import heat_sources, influence, trajectory
from backend.app.models.ranking import rank_fires
from backend.app.services import firms_client, wind_grid
from backend.app.services.provider_http import ProviderError
from backend.app.snapshot import atomic_write
from backend.app.snapshot_v2 import MODEL_VERSION, canonical, model_inputs
from scripts.build_v2 import _WIND_SPACING_SECONDS, plan_blocks

_ROOT = Path(__file__).resolve().parents[1]
STATIONS_FILE = _ROOT / "evaluation/stations_v2.json"
_CACHE = _ROOT / ".tmp/eval-v2"
_ARCHIVE = "https://openaq-data-archive.s3.amazonaws.com/records/csv.gz"
PRODUCTS = {2025: "VIIRS_NOAA20_SP", 2026: "VIIRS_NOAA20_NRT"}
SEASON = ((10, 3), (11, 30))
TARGET_HOUR = 9
MIN_HOURS, MIN_STATION_SHARE, MIN_STATIONS, MAX_PM25 = 18, 0.8, 10, 1500
BLOCK, RESAMPLES, SEED = 7, 10_000, 20261224
_MAX_BYTES = 5_000_000
_REQUESTS = 24
_TRIES = 3

NUMBERS = ("v2_influence", "fire_count", "total_frp", "v1_total", "stagnation", "previous_pm25")
# name: (spread fraction, hours either side, only this model's paths)
VARIANTS = {
    "spread_5pct": (0.05, None, None), "spread_15pct": (0.15, None, None),
    "hours_1": (None, 1, None), "hours_6": (None, 6, None),
    "era5_only": (None, None, "era5"), "gfs_only": (None, None, "gfs"),
    "icon_only": (None, None, "icon"),
}


def season_days(year):
    first, last = (date(year, *end) for end in SEASON)
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def target_of(day):
    return datetime(day.year, day.month, day.day, TARGET_HOUR, tzinfo=timezone.utc)


def _sha(content):
    return hashlib.sha256(content).hexdigest()


def stations():
    return json.loads(STATIONS_FILE.read_bytes())["stations"]


# Fetch

def pm25_names(year):
    """Daily files 1 October to 1 December: they cover every window whether days are local or UTC."""
    first = date(year, 10, 1)
    for n in range((date(year, 12, 1) - first).days + 1):
        day = first + timedelta(days=n)
        for station in stations():
            number = station["id"]
            yield (f"pm25/{number}/location-{number}-{day:%Y%m%d}.csv.gz",
                   f"{_ARCHIVE}/locationid={number}/year={day.year}/month={day:%m}/"
                   f"location-{number}-{day:%Y%m%d}.csv.gz")


def download(url, path):
    """Save one archive file. False when the archive has no such day."""
    if path.is_file():
        return True
    for attempt in range(_TRIES):
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                body = response.read(_MAX_BYTES + 1)
            if len(body) > _MAX_BYTES:
                raise ValueError("Archive file is too large")
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(body, path)
            return True
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return False
            if attempt == _TRIES - 1:
                raise
        except OSError:
            if attempt == _TRIES - 1:
                raise
        sleep(2 ** attempt)


def fire_files(folder, year):
    name = re.compile(rf"{PRODUCTS[year]}_{year}-1[01]-[0-9]{{2}}_[0-9]+\.csv")
    paths = sorted(p for p in Path(folder).iterdir() if name.fullmatch(p.name))
    if not paths:
        raise ValueError("No saved fire files for a season")
    return paths


def wind_blocks():
    for year in PRODUCTS:
        targets = [target_of(day) for day in season_days(year)]
        for models, group in plan_blocks(targets, lambda t: wind_grid.HISTORICAL_MODELS):
            for model in models:
                yield f"wind/{model.key}_{group[0]:%Y%m%d}.json.gz", model, group


def fetch(cache, fires):
    cache = Path(cache)
    inputs = []
    for year in PRODUCTS:
        for source in fire_files(fires, year):
            path = cache / "fires" / source.name
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(source.read_bytes(), path)
            inputs.append(f"fires/{source.name}")
    wanted = [item for year in PRODUCTS for item in pm25_names(year)]
    with ThreadPoolExecutor(_REQUESTS) as pool:
        found = list(pool.map(lambda item: download(item[1], cache / item[0]), wanted))
    inputs += [name for (name, _), ok in zip(wanted, found, strict=True) if ok]
    missing = [name for (name, _), ok in zip(wanted, found, strict=True) if not ok]
    print(f"PM2.5 files: {len(wanted) - len(missing)} saved, {len(missing)} missing")

    last = None
    for name, model, group in wind_blocks():
        path = cache / name
        if not path.is_file():
            if last is not None:
                sleep(max(0.0, last + _WIND_SPACING_SECONDS - monotonic()))
            last = monotonic()
            body = wind_grid.fetch_block(model, group[0], group[-1])
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(gzip.compress(body, mtime=0), path)
            print(f"{name} saved", flush=True)
        inputs.append(name)
    write_manifest(cache, inputs, missing)


def write_manifest(cache, inputs, missing):
    atomic_write(canonical({
        "files": {name: _sha((cache / name).read_bytes()) for name in inputs},
        "stations_sha256": _sha(STATIONS_FILE.read_bytes()),
        "missing_pm25": sorted(missing),
    }) + b"\n", cache / "manifest.json")


def verify(cache):
    """The manifest, after checking that the inputs are exactly the files it lists."""
    manifest = json.loads((cache / "manifest.json").read_bytes())
    if manifest["stations_sha256"] != _sha(STATIONS_FILE.read_bytes()):
        raise ValueError("The station list differs from the manifest")
    present = {
        p.relative_to(cache).as_posix()
        for folder in ("fires", "pm25", "wind") for p in (cache / folder).rglob("*") if p.is_file()
    }
    if present != set(manifest["files"]):
        raise ValueError("Input files differ from the manifest")
    for name, digest in manifest["files"].items():
        if _sha((cache / name).read_bytes()) != digest:
            raise ValueError("An input file differs from the manifest")
    return manifest


# PM2.5

def parse_readings(body, number):
    """(readings as (sensor, UTC time, value), rejected count) of one station's daily file."""
    with gzip.GzipFile(fileobj=io.BytesIO(body)) as file:
        text = file.read(_MAX_BYTES + 1)
    if len(text) > _MAX_BYTES:
        raise ValueError("Archive file is too large")
    readings, rejected = [], 0
    for row in csv.DictReader(io.StringIO(text.decode("utf-8-sig"))):
        if row["parameter"] != "pm25":
            continue
        if int(row["location_id"]) != number:
            raise ValueError("Archive file holds another station")
        try:
            value = float(row["value"])
            when = datetime.fromisoformat(row["datetime"])
        except (TypeError, ValueError):
            rejected += 1
            continue
        if when.utcoffset() is None or row["units"] != "µg/m³" or not 0 < value <= MAX_PM25:
            rejected += 1
            continue
        readings.append((int(row["sensors_id"]), when.astimezone(timezone.utc), value))
    return readings, rejected


def station_days(readings, days):
    """{day: 24 h mean} of the valid station days, from the sensor with most valid hours in days.

    A day runs from 21:00 UTC the day before (inclusive) to 21:00 UTC (exclusive). The day
    before the first one is returned too, for the previous day's value.
    """
    sensors = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for sensor, when, value in readings:
        hour = when.replace(minute=0, second=0, microsecond=0)
        sensors[sensor][(hour + timedelta(hours=3)).date()][hour].append(value)
    if not sensors:
        return {}
    best = sensors[min(sensors, key=lambda s: (-sum(len(sensors[s].get(d, ())) for d in days), s))]
    result = {}
    for day in [days[0] - timedelta(days=1), *days]:
        hours = [math.fsum(values) / len(values) for values in best.get(day, {}).values()]
        if len(hours) >= MIN_HOURS and len(set(hours)) > 1:
            result[day] = math.fsum(hours) / len(hours)
    return result


def delhi_values(by_station, days):
    """({day: median of the valid stations}, the valid station ids)."""
    needed = math.ceil(MIN_STATION_SHARE * len(days))
    valid = sorted(s for s, values in by_station.items() if sum(d in values for d in days) >= needed)
    result = {}
    for day in [days[0] - timedelta(days=1), *days]:
        values = [by_station[s][day] for s in valid if day in by_station[s]]
        if len(values) >= MIN_STATIONS:
            result[day] = median(values)
    return result, valid


# Fires, weather and model

def window(fires, target):
    """Detections in (target - 48 h, target]."""
    start = target - influence.LOOKBACK
    return [f for f in fires if start < datetime.fromisoformat(f["acquired_at"]) <= target]


def season_fires(folder, year):
    """(all detections 1 October to 30 November, heat source points from them)."""
    batch = firms_client.parse_range(
        [p.read_bytes() for p in fire_files(folder, year)],
        date(year, 10, 1), date(year, 11, 30), PRODUCTS[year],
    )
    return batch.fires, heat_sources.source_points(batch.fires)


def without_heat(fires, points, year):
    catalogue = heat_sources.Catalogue(
        date(year, 10, 1), date(year, 11, 30), PRODUCTS[year], len(fires),
        tuple(map(tuple, points)),
    )
    return catalogue.split(fires)[0]


def check_catalogue(points, count):
    """The 2026 points must be those of the committed catalogue."""
    catalogue = heat_sources.load()
    if tuple(map(tuple, points)) != catalogue.points or count != catalogue.reference_count:
        raise ValueError("2026 heat sources differ from the committed catalogue")


def v1_total(ensemble, fires):
    """Sum of v1's raw plume values, with ERA5 10 m wind at the target."""
    grid = ensemble.grids["era5"]
    u, v = trajectory.interpolate((grid.u10, grid.v10), len(grid.hours) - 1, *LIVE_TARGET)
    wind = {"speed_ms": math.hypot(u, v), "dir_deg": math.degrees(math.atan2(u, v)) % 360}
    target = dict(zip(("lat", "lon"), LIVE_TARGET, strict=True))
    hours = (ensemble.target_at - REFERENCE_TIME).total_seconds() / 3600
    return math.fsum(row["concentration_raw"] for row in rank_fires(fires, wind, target, hours))


def stagnation(ensemble):
    """Minus the mean of wind speed x mixing height at Delhi over (target - 24 h, target]."""
    means = []
    for grid in ensemble.grids.values():
        if grid.mixing_height_m is None:
            continue
        tables = (grid.u10, grid.v10, grid.u100, grid.v100, grid.mixing_height_m)
        products = []
        for hour in range(len(grid.hours) - 24, len(grid.hours)):
            u10, v10, u100, v100, height = trajectory.interpolate(tables, hour, *LIVE_TARGET)
            products.append(math.hypot((u10 + u100) / 2, (v10 + v100) / 2) * height)
        means.append(math.fsum(products) / len(products))
    return -math.fsum(means) / len(means)


def v2_total(result):
    total = math.fsum(fire.influence for fire in result.fires)
    models = result.fires[0].model_influence if result.fires else ()
    if result.fires:
        mean = math.fsum(f.model_influence[m] for f in result.fires for m in models) / len(models)
        if not math.isclose(total, mean, rel_tol=1e-9):
            raise ValueError("v2 total is not the equal-weight mean over models")
    return total


@contextmanager
def settings(spread=None, hours=None):
    """Change the influence settings for one sensitivity run, then restore them."""
    saved = influence.SIGMA_FRACTION, influence.OFFSET_HOURS
    try:
        if spread is not None:
            influence.SIGMA_FRACTION = spread
        if hours is not None:
            influence.OFFSET_HOURS = tuple(range(-hours, hours + 1))
        yield
    finally:
        influence.SIGMA_FRACTION, influence.OFFSET_HOURS = saved


def _largest(result):
    areas = [a for a in result.areas if a.influence > 0]
    return max(areas, key=lambda a: a.influence).district if areas else None


def _first_supported(result):
    return result.areas[0].district if result.status == "agree" and result.areas else None


def score_day(job):
    """Every number of one day that comes from fires and weather."""
    ensemble, fires = job
    paths = trajectory.trace_ensemble(ensemble)
    inputs = model_inputs(fires)
    main = influence.score_fires(ensemble, inputs, paths=paths)
    row = {
        "v2_influence": v2_total(main), "fire_count": len(fires),
        "total_frp": math.fsum(f["frp"] for f in fires), "v1_total": v1_total(ensemble, fires),
        "stagnation": stagnation(ensemble),
    }
    same = {}
    for name, (spread, hours, model) in VARIANTS.items():
        # The full ensemble stays, so ICON alone keeps the mixing height it borrows in the main run.
        chosen = paths if model is None else [p for p in paths if p.model == model]
        with settings(spread, hours):
            result = influence.score_fires(ensemble, inputs, paths=chosen)
        row[name] = v2_total(result)
        top = _first_supported if model is None else _largest
        ours, theirs = top(main), top(result)
        same[name] = None if ours is None or theirs is None else ours == theirs
    return row, same


# Statistics

def ranks(values):
    """Average ranks along the last axis."""
    values = np.asarray(values, float)
    less = (values[..., None, :] < values[..., :, None]).sum(-1)
    equal = (values[..., None, :] == values[..., :, None]).sum(-1)
    return less + (equal + 1) / 2


def _correlate(a, b):
    a = a - a.mean(-1, keepdims=True)
    b = b - b.mean(-1, keepdims=True)
    norm = np.sqrt((a * a).sum(-1) * (b * b).sum(-1))
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(norm > 0, (a * b).sum(-1) / norm, np.nan)


def spearman(x, y):
    """Spearman correlation along the last axis; nan where either side is constant."""
    return _correlate(ranks(x), ranks(y))


def partial_spearman(x, y, controls):
    """Rank all, regress the controls out of x and y by least squares, correlate the residuals.

    x, y and each control are [..., n]; ranks are taken within each row.
    """
    x, y, *controls = (np.atleast_2d(ranks(v)) for v in (x, y, *controls))
    result = np.empty(len(x))
    for i in range(len(x)):
        design = np.column_stack([np.ones(x.shape[1]), *(c[i] for c in controls)])
        both = np.column_stack([x[i], y[i]])
        rest = both - design @ np.linalg.lstsq(design, both, rcond=None)[0]
        # Rounding noise left by an exact fit is not variation.
        rest[:, np.abs(rest).max(0) < 1e-9] = 0.0
        result[i] = _correlate(rest[:, 0], rest[:, 1])
    return result


def block_indices(n, resamples=None, seed=SEED):
    """Moving-block bootstrap positions into a sequence of n days, [resample][n]."""
    resamples = RESAMPLES if resamples is None else resamples
    if n < BLOCK:
        raise ValueError("Fewer days than one block")
    starts = np.random.default_rng(seed).integers(0, n - BLOCK + 1, (resamples, math.ceil(n / BLOCK)))
    return (starts[:, :, None] + np.arange(BLOCK)).reshape(resamples, -1)[:, :n]


def _number(value):
    return None if not math.isfinite(value) else round(float(value), 6)


def _summary(value, samples):
    samples = np.asarray(samples)
    finite = samples[np.isfinite(samples)]
    low, high = np.percentile(finite, (2.5, 97.5)) if len(finite) else (math.nan, math.nan)
    return {"estimate": _number(value), "low": _number(low), "high": _number(high),
            "undefined_resamples": int(len(samples) - len(finite))}


def analyse(rows):
    """Tests 1 to 3 and the sensitivity runs of one season's linked days, in day order."""
    values = {key: np.array([row[key] for row in rows], float)
              for key in (*NUMBERS, *VARIANTS, "pm25")}
    index = block_indices(len(rows))
    pm = values["pm25"]
    rho = {key: float(spearman(values[key], pm)) for key in (*NUMBERS, *VARIANTS)}
    samples = {key: spearman(values[key][index], pm[index]) for key in (*NUMBERS, *VARIANTS)}
    test = ("v2_influence", "pm25", "stagnation", "previous_pm25")
    partial = partial_spearman(values[test[0]], pm, [values[k] for k in test[2:]])[0]
    partial_samples = partial_spearman(
        values[test[0]][index], pm[index], [values[k][index] for k in test[2:]],
    )
    return {
        "test1_spearman": {key: _summary(rho[key], samples[key]) for key in NUMBERS},
        "test2_v2_minus_total_frp": _summary(
            rho["v2_influence"] - rho["total_frp"], samples["v2_influence"] - samples["total_frp"],
        ),
        "test3_partial_v2": _summary(partial, partial_samples),
        "sensitivity_spearman": {key: _summary(rho[key], samples[key]) for key in VARIANTS},
    }


WORDING = {
    "test1": "v2 rises and falls with PM2.5",
    "test2": "v2 does better than total FRP",
    "test3": "v2 adds information beyond weather and the day before",
}


def verdicts(seasons):
    result = {}
    for test, sentence in WORDING.items():
        intervals = {}
        for year, season in seasons.items():
            found = season[{"test1": "test1_spearman", "test2": "test2_v2_minus_total_frp",
                            "test3": "test3_partial_v2"}[test]]
            intervals[year] = found["v2_influence"] if test == "test1" else found
        shown = all(i["low"] is not None and i["low"] > 0 for i in intervals.values())
        worse = [y for y, i in intervals.items() if i["high"] is not None and i["high"] < 0]
        text = sentence if shown else f"not shown: {sentence}"
        if worse:
            text += f"; v2 did worse in {' and '.join(worse)}"
        result[test] = text
    return result


# Run

def evaluate_season(cache, manifest, year, pool_map):
    days = season_days(year)
    by_station, rejected, files = {}, 0, 0
    for station in stations():
        readings = []
        prefix = f"pm25/{station['id']}/location-{station['id']}-{year}"
        for name in sorted(n for n in manifest["files"] if n.startswith(prefix)):
            found, bad = parse_readings((cache / name).read_bytes(), station["id"])
            readings += found
            rejected += bad
            files += 1
        by_station[station["id"]] = station_days(readings, days)
    pm25, valid = delhi_values(by_station, days)

    every, points = season_fires(cache / "fires", year)
    if year == 2026:
        check_catalogue(points, len(every))
    kept = without_heat(every, points, year)

    bodies = {}
    for name, model, group in wind_blocks():
        if group[0].year == year:
            body = gzip.decompress((cache / name).read_bytes())
            for target in group:
                bodies.setdefault(target.date(), {})[model.key] = body

    dropped, linked, jobs = Counter(), [], []
    failures = Counter()
    for day in days:
        target = target_of(day)
        models = wind_grid.HISTORICAL_MODELS
        try:
            ensemble = wind_grid.parse_ensemble(models, target, bodies[day])
            failures.update(ensemble.failures)
            complete = not ensemble.failures
        except ProviderError:
            failures["fewer_than_two_models"] += 1
            complete = False
        reasons = [reason for reason, bad in (
            ("pm25", day not in pm25), ("previous_pm25", day - timedelta(days=1) not in pm25),
            ("weather", not complete),
        ) if bad]
        if reasons:
            dropped["+".join(reasons)] += 1
            continue
        linked.append(day)
        jobs.append((ensemble, window(kept, target)))

    rows, same = [], []
    for day, (row, matches) in zip(linked, pool_map(score_day, jobs), strict=True):
        rows.append({"season": year, "date": day.isoformat(), **row,
                     "previous_pm25": pm25[day - timedelta(days=1)], "pm25": pm25[day]})
        same.append(matches)

    result = analyse(rows)
    result["top_area_same"] = {}
    for name in VARIANTS:
        compared = [m[name] for m in same if m[name] is not None]
        result["top_area_same"][name] = {
            "same": sum(compared), "days": len(compared),
            "share": _number(sum(compared) / len(compared)) if compared else None,
        }
    result["coverage"] = {
        "season_days": len(days), "linked_days": len(linked),
        "dropped_days": dict(sorted(dropped.items())),
        "wind_model_failures": dict(sorted(failures.items())),
        "stations_listed": len(stations()),
        "stations_with_readings": sum(bool(v) for v in by_station.values()),
        "stations_valid": len(valid),
        "station_days_needed": math.ceil(MIN_STATION_SHARE * len(days)),
        "station_valid_days": {
            str(s): sum(d in values for d in days) for s, values in by_station.items()
        },
        "pm25_files": files,
        "pm25_files_missing": sum(f"-{year}" in name for name in manifest["missing_pm25"]),
        "pm25_readings_rejected": rejected,
        "fire_detections": len(every), "heat_source_points": len(points),
        "heat_source_detections": len(every) - len(kept),
    }
    return rows, result


def run(cache, output, workers=None):
    cache, output = Path(cache), Path(output)
    manifest = verify(cache)
    workers = max(1, (os.cpu_count() or 2) // 2) if workers is None else workers
    rows, seasons = [], {}
    pool = ProcessPoolExecutor(workers) if workers > 1 else None
    try:
        for year in PRODUCTS:
            found, seasons[str(year)] = evaluate_season(
                cache, manifest, year, pool.map if pool else map,
            )
            rows += found
    finally:
        if pool:
            pool.shutdown()
    table = io.StringIO()
    writer = csv.DictWriter(table, list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    daily = table.getvalue().encode()
    report = {
        "protocol": "evaluation/PROTOCOL_V2.md", "model_version": MODEL_VERSION,
        "bootstrap": {
            "block_days": BLOCK, "resamples": RESAMPLES, "seed": SEED, "interval": "95% percentile",
            "sequence": "moving blocks over the linked days in date order, after dropped days are removed",
        },
        "pm25_time": "UTC hour in which the reported time falls; OpenAQ reports period end",
        "checksums": {
            "manifest_sha256": _sha((cache / "manifest.json").read_bytes()),
            "stations_sha256": manifest["stations_sha256"], "daily_csv_sha256": _sha(daily),
        },
        "seasons": seasons, "wording": verdicts(seasons),
    }
    output.mkdir(parents=True, exist_ok=True)
    atomic_write(daily, output / "daily.csv")
    atomic_write(json.dumps(report, indent=1, sort_keys=True).encode() + b"\n",
                 output / "report.json")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("fetch", "run"):
        command = commands.add_parser(name)
        command.add_argument("--cache", type=Path, default=_CACHE)
        if name == "fetch":
            command.add_argument("--fires", type=Path, required=True)
        else:
            command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "fetch":
        fetch(args.cache, args.fires)
    else:
        run(args.cache, args.output)


if __name__ == "__main__":
    main()
