"""Stage a checked last-good snapshot and bounded health history for publication."""

import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from .services.provider_http import ProviderError
from .snapshot import atomic_write, utc_text, validate_snapshot, write_snapshot

_SOURCES = ("firms", "open_meteo")
_STATUS = {"ok", "empty", "unavailable", "invalid", "unattempted"}
_HISTORY = 56
_RUN_LINK = r"https://github\.com/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+/actions/runs/[0-9]+"


def _safe_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value) is not None


def _time(value):
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("Expected UTC health timestamp")
    return datetime.fromisoformat(value)


def _valid_run_link(value):
    return value is None or (isinstance(value, str) and re.fullmatch(_RUN_LINK, value) is not None)


def validate_health(health, snapshot):
    try:
        attempts = health["recent_attempts"]
        if health["schema_version"] != 1 or not isinstance(attempts, list) or not 1 <= len(attempts) <= _HISTORY:
            raise ValueError("Invalid health history")
        if health["latest_attempt"] != attempts[-1]:
            raise ValueError("Latest attempt must match the history")
        seen = set()
        previous_end = None
        for attempt in attempts:
            run_id = attempt["run_id"]
            if not _valid_run_link(attempt.get("run_url")):
                raise ValueError("Invalid GitHub Actions run link")
            start, end = _time(attempt["started_at"]), _time(attempt["finished_at"])
            duration = attempt["duration_ms"]
            if (not _safe_id(run_id) or run_id in seen or start > end or (previous_end and end < previous_end)
                    or type(duration) is not int or duration < 0):
                raise ValueError("Invalid attempt timing or identifier")
            seen.add(run_id)
            previous_end = end
            if set(attempt["sources"]) != set(_SOURCES) or any(
                item not in _STATUS for item in attempt["sources"].values()
            ):
                raise ValueError("Invalid source status")
            counts = attempt["counts"]
            if counts is not None and (
                set(counts) != {"received", "accepted", "excluded", "duplicate", "invalid"}
                or any(type(value) is not int or value < 0 for value in counts.values())
            ):
                raise ValueError("Invalid observation counts")
            if attempt["outcome"] == "success" and attempt["failure_code"] is None:
                continue
            if attempt["outcome"] != "failed" or not _safe_id(attempt["failure_code"]):
                raise ValueError("Invalid attempt outcome")
        expected_success = None if snapshot is None else {
            "snapshot_id": snapshot["snapshot_id"], "generated_at": snapshot["generated_at"],
            "target_at": snapshot["target_at"],
        }
        if health["last_success"] != expected_success:
            raise ValueError("Health and snapshot identities do not match")
        if snapshot is not None and _time(snapshot["generated_at"]) > previous_end:
            raise ValueError("Snapshot generated after the latest attempt")
        if snapshot is None and any(attempt["outcome"] == "success" for attempt in attempts):
            raise ValueError("A successful attempt requires a snapshot")
    except (KeyError, TypeError, OverflowError) as error:
        raise ValueError("Invalid health structure") from error


def read_live_bundle(directory, kind="observations"):
    if directory is None:
        return None, None, []
    directory = Path(directory)
    health = json.loads((directory / "health.json").read_bytes())
    latest = directory / "latest.json"
    payload = latest.read_bytes() if latest.exists() else None
    snapshot = json.loads(payload) if payload is not None else None
    if snapshot is not None:
        validate_snapshot(snapshot)
        if snapshot["mode"] != "live" or snapshot["dataset_kind"] != kind:
            raise ValueError("Previous snapshot kind mismatch")
    validate_health(health, snapshot)
    return snapshot, payload, health["recent_attempts"]


def _failure(error, sources):
    if isinstance(error, ProviderError) and error.provider in _SOURCES:
        code = error.code
        if code in ("invalid_records", "invalid_header", "invalid_wind"):
            sources[error.provider] = "invalid"
        else:
            sources[error.provider] = "unavailable"
        return f"{error.provider}_{code}" if _safe_id(code) else "provider_failure"
    return "snapshot_build_failed"


def fire_counts(counts):
    return {
        "received": counts.received, "accepted": counts.accepted, "duplicate": counts.duplicate,
        "excluded": counts.excluded, "invalid": sum(counts.invalid.values()),
    }


def stage_run(build, *, output, previous, run_id, kind, run_url=None, now=None):
    """Prepare one attempt in a fresh directory. The previous directory is read-only."""
    now = now or (lambda: datetime.now(timezone.utc))
    output = Path(output)
    if not _safe_id(run_id) or not _valid_run_link(run_url):
        raise ValueError("Invalid run ID or GitHub Actions run link")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Recovery output directory must be empty")
    old, payload, attempts = read_live_bundle(previous, kind)
    start, tick = now(), monotonic()
    sources = dict.fromkeys(_SOURCES, "unattempted")
    counts = None
    try:
        snapshot = build(sources)
    except (ProviderError, ValueError, OSError) as error:
        failure = _failure(error, sources)
        if isinstance(error, ProviderError) and error.counts is not None:
            counts = fire_counts(error.counts)
        snapshot = old
    else:
        validate_snapshot(snapshot)
        if snapshot["mode"] != "live" or snapshot["dataset_kind"] != kind:
            raise ValueError("Candidate snapshot kind mismatch")
        if old is not None and _time(snapshot["target_at"]) < _time(old["target_at"]):
            raise ValueError("Candidate target hour predates last success")
        counts = snapshot["sources"]["fires"]["counts"]
        failure = None

    attempt = {
        "run_id": run_id, "run_url": run_url, "started_at": utc_text(start), "finished_at": utc_text(now()),
        "duration_ms": math.floor((monotonic() - tick) * 1000),
        "outcome": "failed" if failure else "success", "failure_code": failure,
        "counts": counts, "sources": sources,
    }
    history = [item for item in attempts if item["run_id"] != run_id]
    health = {
        "schema_version": 1, "latest_attempt": attempt, "recent_attempts": (history + [attempt])[-_HISTORY:],
        "last_success": None if snapshot is None else {
            "snapshot_id": snapshot["snapshot_id"], "generated_at": snapshot["generated_at"],
            "target_at": snapshot["target_at"],
        },
    }
    validate_health(health, snapshot)
    # Publish this directory only after staging completes. A failed write cannot affect the prior copy.
    if failure and payload is not None:
        atomic_write(payload, output / "latest.json")
    if not failure:
        write_snapshot(snapshot, output / "latest.json")
    atomic_write((json.dumps(health, sort_keys=True, allow_nan=False) + "\n").encode(), output / "health.json")
    return health
