"""Reproduce the preregistered arrival-day transport comparison from frozen CSV inputs."""

import argparse
import csv
import hashlib
import io
import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import correlation, fmean

from backend.app.config import LIVE_BBOX, LIVE_TARGET
from backend.app.models.plume import concentration, haversine_km
from backend.app.models.ranking import MODEL_VERSION

OPERATOR = "utc-arrival-proxy-v1"
PREDICTORS = ("fire_count", "total_frp_mw", "transport_relative")
HORIZON = timedelta(hours=48)
MIN_PM_HOURS = 18


def _days(start, end):
    return (start + timedelta(days=index) for index in range((end - start).days + 1))


def _utc(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Input timestamps require explicit timezone offsets")
    return parsed.astimezone(timezone.utc)


def _hour(value):
    return value.replace(minute=0, second=0, microsecond=0)


def _number(value, lower=0, upper=math.inf):
    number = float(value)
    if not math.isfinite(number) or not lower <= number <= upper:
        raise ValueError("Non-finite or out-of-range input")
    return number


def _read_csv(directory, source, fields):
    path = (directory / source["file"]).resolve()
    if not path.is_relative_to(directory):
        raise ValueError("Input file outside manifest directory")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != source["sha256"]:
        raise ValueError(f"Input checksum mismatch: {path.name}")
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
    if set(reader.fieldnames or []) != set(fields) or len(reader.fieldnames) != len(fields):
        raise ValueError(f"Invalid header: {path.name}")
    rows = list(reader)
    if any(None in row or None in row.values() for row in rows):
        raise ValueError(f"Invalid row width: {path.name}")
    return rows


def _hourly(rows, parse):
    result = {}
    for row in rows:
        stamp = _utc(row["time"])
        if stamp != _hour(stamp) or stamp in result:
            raise ValueError("Expected unique UTC-aligned hourly samples")
        result[stamp] = parse(row)
    return result


def _parse_pm(row):
    if row["quality"] == "valid":
        return _number(row["pm25_ug_m3"])
    if row["quality"] in {"missing", "invalid"}:
        return None
    raise ValueError("Unknown PM2.5 quality flag")


def _ranks(values):
    ordered = sorted(range(len(values)), key=values.__getitem__)
    result = [0] * len(values)
    first = 0
    while first < len(ordered):
        end = first + 1
        while end < len(ordered) and values[ordered[end]] == values[ordered[first]]:
            end += 1
        for i in ordered[first:end]:
            result[i] = (first + 1 + end) / 2
        first = end
    return result


def _comparisons(rows):
    matched = [row for row in rows if not row["exclusions"]]
    observed = [row["pm25_ug_m3"] for row in matched]
    stats = {}
    for key in PREDICTORS:
        values = [row[key] for row in matched]
        valid = len(matched) >= 3 and len(set(values)) > 1 and len(set(observed)) > 1
        stats[key] = {
            "n": len(matched),
            "pearson": correlation(values, observed) if valid else None,
            "spearman": correlation(_ranks(values), _ranks(observed)) if valid else None,
        }
    counts = defaultdict(int)
    for row in rows:
        for reason in row["exclusions"]:
            counts[reason] += 1
    return {"candidate_days": len(rows), "matched_days": len(matched), "exclusions": dict(counts), "statistics": stats}


def evaluate_episode(episode, directory):
    start, end = (date.fromisoformat(episode[key]) for key in ("start", "end"))
    if end < start:
        raise ValueError("Episode end precedes start")
    warmup = start - HORIZON
    fire_source, wind_source, pm_source = (episode["sources"][key] for key in ("fires", "wind", "pm25"))
    coverage = {date.fromisoformat(day) for day in fire_source["covered_utc_days"]}
    fires = _read_csv(directory, fire_source, ("id", "time", "lat", "lon", "frp_mw"))
    wind = _hourly(_read_csv(directory, wind_source, ("time", "speed_ms", "from_deg")),
                   lambda row: (_number(row["speed_ms"]), (_number(row["from_deg"], 0, 360) + 180) % 360))
    pm = _hourly(_read_csv(directory, pm_source, ("time", "pm25_ug_m3", "quality")), _parse_pm)
    counts, power, arrival, pm_days = (defaultdict(list) for _ in range(4))
    missing_wind = set()
    seen = set()
    calm = late = 0
    west, south, east, north = LIVE_BBOX
    target_lat, target_lon = LIVE_TARGET
    for row in fires:
        acquired = _utc(row["time"])
        lat, lon = _number(row["lat"], south, north), _number(row["lon"], west, east)
        frp = _number(row["frp_mw"])
        if not row["id"] or row["id"] in seen or acquired.date() not in coverage:
            raise ValueError("Duplicate detection or detection outside documented fire coverage")
        seen.add(row["id"])
        day = acquired.date()
        if not warmup <= day <= end:
            continue
        counts[day].append(row["id"])
        power[day].append(frp)
        weather = wind.get(_hour(acquired))
        if weather is None:
            missing_wind.update(_days(day, (acquired + HORIZON).date()))
            continue
        speed, direction = weather
        if speed == 0:
            calm += 1
            continue
        distance = haversine_km(lat, lon, target_lat, target_lon)
        duration = distance / (3.6 * speed)
        if duration > 48:
            late += 1
            continue
        arrival_day = (acquired + timedelta(hours=duration)).date()
        arrival[arrival_day].append(concentration(lat, lon, frp, speed, direction, target_lat, target_lon))
    for stamp, value in pm.items():
        if value is not None:
            pm_days[stamp.date()].append(value)

    rows = []
    for day in _days(start, end):
        history_ok = all(previous in coverage for previous in _days(day - HORIZON, day))
        pm_hours = len(pm_days[day])
        bad_wind = day in missing_wind
        reasons = []
        if not history_ok:
            reasons.append("fire_coverage")
        if bad_wind:
            reasons.append("missing_wind")
        if pm_hours < MIN_PM_HOURS:
            reasons.append("pm_coverage")
        rows.append({
            "episode": episode["id"], "utc_day": day.isoformat(),
            "fire_count": len(counts[day]) if day in coverage else None,
            "total_frp_mw": math.fsum(power[day]) if day in coverage else None,
            "transport_relative": math.fsum(arrival[day]) if history_ok and not bad_wind else None,
            "pm25_ug_m3": fmean(pm_days[day]) if pm_hours >= MIN_PM_HOURS else None,
            "valid_pm_hours": pm_hours, "exclusions": reasons,
        })
    return rows, {**_comparisons(rows), "calm_detections": calm, "beyond_horizon": late}


def run(manifest_path):
    manifest_path = Path(manifest_path).resolve()
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    if manifest["schema_version"] != 1 or manifest["operator"] != OPERATOR:
        raise ValueError("Unsupported evaluation contract")
    kind = manifest["kind"]
    if kind not in {"synthetic_fixture", "ground_station", "modelled_air_quality"}:
        raise ValueError("Unknown evaluation data kind")
    if kind != "synthetic_fixture" and (not manifest.get("approved") or len(manifest["episodes"]) not in (2, 3)):
        raise ValueError("Empirical evaluation requires an approved two- or three-episode manifest")
    if kind != "synthetic_fixture":
        identifiers = {
            (episode["sources"]["fires"]["product"], episode["sources"]["wind"]["product"],
             episode["sources"]["pm25"]["series_id"])
            for episode in manifest["episodes"]
        }
        if len(identifiers) != 1 or not all(next(iter(identifiers))):
            raise ValueError("Empirical episodes must share one fire product, wind product and PM series")
    rows, summaries = [], {}
    for episode in manifest["episodes"]:
        if episode["id"] in summaries:
            raise ValueError("Duplicate episode ID")
        if episode["sources"]["pm25"]["kind"] != kind:
            raise ValueError("Modelled, measured and synthetic PM2.5 require separate manifests")
        series, summary = evaluate_episode(episode, manifest_path.parent)
        rows.extend(series)
        summaries[episode["id"]] = summary
    if not rows:
        raise ValueError("No episode data")
    if len({row["utc_day"] for row in rows}) != len(rows):
        raise ValueError("Pooled UTC days must not overlap")
    return rows, {
        "schema_version": 1, "operator": OPERATOR, "model_version": MODEL_VERSION, "kind": kind,
        "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "episodes": summaries, "pooled_descriptive": _comparisons(rows),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--verify-inputs", action="store_true", help="Verify frozen input hashes (always enabled)")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        rows, report = run(args.manifest)
    except (OSError, ValueError, TypeError, KeyError, csv.Error) as error:
        parser.exit(1, f"Evaluation failed: {error}\n")
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "daily.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({**row, "exclusions": ";".join(row["exclusions"])} for row in rows)
    (args.output / "report.json").write_bytes(
        (json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    )
    print(f"{report['kind']}: {report['pooled_descriptive']['matched_days']} matched UTC days")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
