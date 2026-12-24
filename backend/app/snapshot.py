"""Public snapshot v1, independent of the ranking model's version."""

import hashlib
import json
import math
import os
import re
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

from .config import LIVE_BBOX, LIVE_TARGET, REFERENCE_TIME, require_utc_hour
from .models.ranking import MODEL_VERSION, rank_fires

SCHEMA_VERSION = 1
# Windows refuses to replace a file while another program has it open. Try again for about 3 s.
_REPLACE_WAITS = (0.05, 0.1, 0.2, 0.4, 0.8, 1.6)


def utc_text(value):
    return value.isoformat().replace("+00:00", "Z")


def _utc(value):
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("Expected UTC timestamp ending in Z")
    parsed = datetime.fromisoformat(value)
    if utc_text(parsed) != value:
        raise ValueError("Expected canonical ISO 8601 timestamp")
    return parsed


def _json(data):
    return json.dumps(data, allow_nan=False, ensure_ascii=False, sort_keys=True).encode("utf-8")


def _id(data):
    content = {key: value for key, value in data.items() if key != "snapshot_id"}
    return hashlib.sha256(_json(content)).hexdigest()


def make_snapshot(*, mode, dataset_kind, code_sha, generated_at, target_at, target, bbox,
                  window_start, window_end, fires, wind, sources):
    """Build full-batch output using model-compatible adapter records."""
    hours = (target_at - REFERENCE_TIME).total_seconds() / 3600
    acquired = {fire["id"]: fire["acquired_at"] for fire in fires}
    results = rank_fires(fires, {"speed_ms": wind["speed_ms"], "dir_deg": wind["towards_deg"]}, target, hours)
    candidates = [
        {
            "id": row["fire_id"], "lat": row["lat"], "lon": row["lon"],
            "frp_mw": row["frp"], "acquired_at": acquired[row["fire_id"]],
            "detection_confidence": row["detection_confidence"],
            "concentration_raw": row["concentration_raw"],
            "concentration_normalized": row["concentration_normalized"],
            "alignment": row["wind_alignment_score"], "timing": row["time_score"],
            "angle_deg": row["angle_deg"], "distance_km": row["distance_km"],
            "travel_hours": row["expected_travel_hours"] if wind["speed_ms"] > 0 else None,
            "elapsed_hours": row["actual_gap_hours"], "points": row["points"],
            "total": round(100 * row["confidence"], 1),
        } for row in results
    ]
    data = {
        "schema_version": SCHEMA_VERSION, "model_version": MODEL_VERSION, "code_sha": code_sha,
        "mode": mode, "dataset_kind": dataset_kind, "state": "active" if candidates else "quiet",
        "generated_at": utc_text(generated_at), "target_at": utc_text(target_at),
        "window_start": utc_text(window_start), "window_end": utc_text(window_end),
        "stale_after": utc_text(target_at + timedelta(hours=6)) if mode == "live" else None,
        "target": target, "bbox": list(bbox), "wind": wind, "sources": sources,
        "candidates": candidates,
    }
    data["snapshot_id"] = _id(data)
    validate_snapshot(data)
    return data


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _between(value, lo, hi):
    return type(value) in (int, float) and math.isfinite(value) and lo <= value <= hi


def _location(lat, lon):
    _require(_between(lat, -90, 90) and _between(lon, -180, 180), "Invalid coordinates")


def _candidate(row, wind, start, end, bounds, live):
    lat, lon = row["lat"], row["lon"]
    _location(lat, lon)
    acquired = _utc(row["acquired_at"])
    west, south, east, north = bounds
    _require(start <= acquired <= end and (not live or acquired > start), "Observation outside window")
    _require(west <= lon <= east and south <= lat <= north, "Observation outside region")
    confidence = row["detection_confidence"]
    if live:
        _require(confidence in (None, "l", "n", "h"), "Invalid VIIRS confidence")
    else:
        _require(_between(confidence, 0, 100), "Invalid Replay detection confidence")
    for key in ("frp_mw", "concentration_raw", "distance_km"):
        _require(_between(row[key], 0, math.inf), f"Invalid {key}")
    _require(_between(row["angle_deg"], 0, 180), "Invalid wind angle")
    if wind["speed_ms"] == 0:
        _require(row["travel_hours"] is None, "Calm wind has no travel estimate")
    else:
        _require(_between(row["travel_hours"], 0, math.inf), "Invalid travel estimate")
    _require(_between(row["elapsed_hours"], 0, math.inf), "Invalid elapsed time")
    factors = (row["concentration_normalized"], row["alignment"], row["timing"])
    _require(all(_between(value, 0, 1) for value in factors), "Invalid score factors")
    weights = {"plume": 50, "alignment": 30, "timing": 20}
    _require(row["points"] == {key: w * f for (key, w), f in zip(weights.items(), factors, strict=True)},
             "Points do not match factors")
    plume, alignment, timing = factors
    total = round(100 * round(min(1, .5 * plume + .3 * alignment + .2 * timing), 3), 1)
    _require(row["total"] == total, "Invalid total")


def validate_snapshot(data):
    """Reject malformed or inconsistent serialized snapshots."""
    try:
        _require(type(data["schema_version"]) is int and data["schema_version"] == SCHEMA_VERSION,
                 "Unsupported schema")
        _require(bool(re.fullmatch(r"[0-9a-f]{40}", data["code_sha"])), "Invalid source revision")
        _require(bool(data["model_version"]) and isinstance(data["model_version"], str), "Invalid model version")
        mode, kind = data["mode"], data["dataset_kind"]
        _require((mode, kind) in {("live", "observations"), ("live", "fixture"), ("replay", "synthetic")},
                 "Invalid dataset mode")
        live = mode == "live"
        start, end, target, generated = (
            _utc(data[key]) for key in ("window_start", "window_end", "target_at", "generated_at")
        )
        _require(start < end == target <= generated, "Inconsistent snapshot times")
        expected_stale = utc_text(target + timedelta(hours=6)) if live else None
        _require(data["stale_after"] == expected_stale, "Invalid freshness limit")
        west, south, east, north = data["bbox"]
        _location(south, west)
        _location(north, east)
        _require(west < east and south < north, "Invalid bounding box")
        _location(data["target"]["lat"], data["target"]["lon"])
        wind = data["wind"]
        _require(_utc(wind["valid_at"]) == target, "Wind hour mismatch")
        _require(_between(wind["speed_ms"], 0, math.inf) and _between(wind["from_deg"], 0, 360)
                 and _between(wind["towards_deg"], 0, 360)
                 and math.isclose(wind["towards_deg"] % 360, (wind["from_deg"] + 180) % 360, abs_tol=1e-9),
                 "Invalid wind")
        fires, weather = (data["sources"][key] for key in ("fires", "wind"))
        expected_fire = "NASA FIRMS" if live else "bundled synthetic"
        weather_options = ("Open-Meteo",) if live else ("bundled synthetic", "bundled ERA5")
        _require(fires["provider"] == expected_fire and weather["provider"] in weather_options,
                 "Invalid source provenance")
        if live:
            require_utc_hour(target)
            _location(weather["grid_lat"], weather["grid_lon"])
            _require(end - start == timedelta(hours=48), "Invalid Live window")
            _require(tuple(data["bbox"]) == LIVE_BBOX
                     and (data["target"]["lat"], data["target"]["lon"]) == LIVE_TARGET, "Invalid Live region")
        for source in (fires, weather):
            _require(target <= _utc(source["retrieved_at"]) <= generated and bool(source["product"])
                     and bool(source["credit"]), "Invalid source metadata")
        _require(fires["frp_unit"] == "MW" and weather["speed_unit"] == "m/s"
                 and weather["direction_unit"] == "degrees", "Invalid source units")
        counts = fires["counts"]
        values = [counts[key] for key in ("received", "accepted", "duplicate", "excluded", "invalid")]
        _require(all(type(value) is int and value >= 0 for value in values), "Invalid counts")
        received, accepted, duplicate, excluded, invalid = values
        _require(invalid == 0 and received == accepted + duplicate + excluded, "Counts do not reconcile")
        candidates = data["candidates"]
        _require(isinstance(candidates, list) and len(candidates) == accepted, "Candidate count mismatch")
        _require(data["state"] == ("active" if candidates else "quiet"), "Invalid empty state")
        ids, previous = set(), 100
        for row in candidates:
            _candidate(row, wind, start, end, data["bbox"], live)
            _require(isinstance(row["id"], str) and bool(row["id"]) and row["id"] not in ids, "Invalid ID")
            _require(row["total"] <= previous, "Candidates out of rank order")
            ids.add(row["id"])
            previous = row["total"]
        latest = max((row["acquired_at"] for row in candidates), default=None)
        _require(fires["newest_detection_at"] == latest, "Newest detection mismatch")
        _require(data["snapshot_id"] == _id(data), "Snapshot checksum mismatch")
    except (KeyError, TypeError, OverflowError) as error:
        raise ValueError("Invalid snapshot structure") from error


def write_snapshot(data, output):
    """Validate serialized bytes, then atomically replace on the same volume."""
    content = _json(data) + b"\n"
    validate_snapshot(json.loads(content))
    atomic_write(content, output)


def atomic_write(content, output):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as temp:
            temp_path = Path(temp.name)
            temp.write(content)
            temp.flush()
            os.fsync(temp.fileno())
        for wait in _REPLACE_WAITS:
            try:
                os.replace(temp_path, output)
                break
            except PermissionError:
                time.sleep(wait)
        else:
            os.replace(temp_path, output)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
