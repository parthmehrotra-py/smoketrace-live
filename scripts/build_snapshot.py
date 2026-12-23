"""Build or validate a Live or labelled offline Replay snapshot."""

import argparse
import json
import math
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic

from backend.app.config import LIVE_TARGET, REFERENCE_TIME, require_utc_hour
from backend.app.data.demo_case import FIRE_EVENTS, TARGET_SPIKE, WIND_FIELD
from backend.app.health import fire_counts, stage_run
from backend.app.services import firms_client, openmeteo_client
from backend.app.services.provider_http import ProviderError
from backend.app.snapshot import make_snapshot, utc_text, validate_snapshot, write_snapshot

_ROOT = Path(__file__).resolve().parents[1]
_SITE = _ROOT / "site"
_LATEST = _SITE / "data/latest.json"


def _now():
    return datetime.now(timezone.utc)


def _live(code_sha, fixture, target_at, statuses=None):
    statuses = {} if statuses is None else statuses
    deadline = monotonic() + 75
    if fixture is None:
        target_at = _now().replace(minute=0, second=0, microsecond=0)
        wind = openmeteo_client.fetch_wind(target_at, deadline=deadline)
        statuses["open_meteo"] = "ok"
        wind_at = _now()
        batch = firms_client.fetch_recent(target_at, deadline=deadline)
        fires_at = _now()
    else:
        wind = openmeteo_client.parse_wind((fixture / "wind.json").read_bytes(), target_at)
        statuses["open_meteo"] = "ok"
        batch = firms_client.parse_recent((fixture / "fires.csv").read_bytes(), target_at)
        wind_at = fires_at = target_at

    statuses["firms"] = "ok" if batch.fires else "empty"
    sources = {
        "fires": {
            "provider": "NASA FIRMS", "product": batch.product, "retrieved_at": utc_text(fires_at),
            "endpoint": "https://firms.modaps.eosdis.nasa.gov/api/area/",
            "credit": "NASA LANCE FIRMS / VIIRS NOAA-20", "frp_unit": "MW",
            "newest_detection_at": max((fire["acquired_at"] for fire in batch.fires), default=None),
            "counts": fire_counts(batch.counts),
        },
        "wind": {
            "provider": "Open-Meteo", "product": "Best Match forecast, hourly 10 m wind",
            "retrieved_at": utc_text(wind_at), "endpoint": "https://open-meteo.com/en/docs",
            "credit": "Open-Meteo, CC BY 4.0. Meteorological FROM converted to TOWARDS.",
            "speed_unit": "m/s", "direction_unit": "degrees", "grid_lat": wind.grid_lat, "grid_lon": wind.grid_lon,
        },
    }
    return make_snapshot(
        mode="live", dataset_kind="fixture" if fixture else "observations", code_sha=code_sha,
        generated_at=target_at if fixture else _now(), target_at=target_at,
        target=dict(zip(("lat", "lon"), LIVE_TARGET, strict=True)), bbox=batch.bbox,
        window_start=batch.window_start, window_end=batch.window_end, fires=batch.fires,
        wind={"valid_at": utc_text(target_at), "speed_ms": wind.speed_ms,
              "from_deg": wind.from_deg, "towards_deg": wind.towards_deg}, sources=sources,
    )


def _replay(code_sha, wind_source):
    target = {key: TARGET_SPIKE[key] for key in ("lat", "lon")}
    target_at = REFERENCE_TIME + timedelta(hours=TARGET_SPIKE["time_hours"])
    if wind_source == "era5":
        from backend.app.services.era5_client import wind_at
        wind = wind_at(target["lat"], target["lon"], TARGET_SPIKE["time_hours"])
        if not all(math.isfinite(value) for value in wind.values()):
            raise ValueError("Bundled ERA5 wind is unavailable at the Replay target")
        wind_provenance = {
            "provider": "bundled ERA5", "product": "ERA5 10 m u/v wind, bundled subset",
            "credit": "Copernicus Climate Change Service / ECMWF",
            "reference": "https://doi.org/10.24381/cds.adbb2d47",
        }
    else:
        wind = WIND_FIELD
        wind_provenance = {"provider": "bundled synthetic", "product": "Fixed wind", "credit": "Team Codevaders"}
    fires = [
        {**fire, "acquired_at": utc_text(REFERENCE_TIME + timedelta(hours=fire["acq_time_hours"]))}
        for fire in FIRE_EVENTS
    ]
    generated = _now()
    sources = {
        "fires": {
            "provider": "bundled synthetic", "product": "Synthetic detection fixture", "credit": "Team Codevaders",
            "retrieved_at": utc_text(generated), "frp_unit": "MW",
            "newest_detection_at": max(fire["acquired_at"] for fire in fires),
            "counts": {"received": len(fires), "accepted": len(fires), "duplicate": 0, "excluded": 0, "invalid": 0},
        },
        "wind": {
            **wind_provenance, "retrieved_at": utc_text(generated), "speed_unit": "m/s", "direction_unit": "degrees",
        },
    }
    return make_snapshot(
        mode="replay", dataset_kind="synthetic", code_sha=code_sha, generated_at=generated,
        target_at=target_at, target=target, bbox=(74, 27, 79, 31),
        window_start=target_at - timedelta(hours=48), window_end=target_at, fires=fires,
        wind={"valid_at": utc_text(target_at), "speed_ms": wind["speed_ms"], "towards_deg": wind["dir_deg"],
              "from_deg": (wind["dir_deg"] + 180) % 360}, sources=sources,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--mode", choices=("live", "replay"))
    action.add_argument("--validate", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--at", type=datetime.fromisoformat)
    parser.add_argument("--wind-source", choices=("synthetic", "era5"))
    parser.add_argument("--run-id", help="Stage a Live run bundle with health and last-good recovery")
    parser.add_argument("--run-url", help="Optional public GitHub Actions run link")
    prior = parser.add_mutually_exclusive_group()
    prior.add_argument("--previous", type=Path, help="Directory containing validated previous publication files")
    prior.add_argument("--bootstrap", action="store_true", help="Explicitly start with no previous publication")
    args = parser.parse_args(argv)
    if args.validate and any((args.output, args.fixture, args.at, args.wind_source, args.run_id,
                              args.previous, args.bootstrap, args.run_url)):
        parser.error("--validate does not accept build options")
    if args.at and not args.fixture:
        parser.error("--at requires a fixture")
    if args.fixture and (args.mode != "live" or args.at is None or args.output is None):
        parser.error("--fixture requires Live mode, --at and a private --output")
    if args.wind_source and args.mode != "replay":
        parser.error("--wind-source requires Replay mode")
    if args.run_id and (args.mode != "live" or args.output is None or not (args.previous or args.bootstrap)):
        parser.error("--run-id requires Live mode, --output, and --previous or --bootstrap")
    if (args.previous or args.bootstrap or args.run_url) and not args.run_id:
        parser.error("--previous, --bootstrap and --run-url require --run-id")
    output = (args.output or (_LATEST if args.mode == "live" else _ROOT / ".tmp/replay.json")).resolve()
    if args.fixture and output.is_relative_to(_SITE.resolve()):
        parser.error("Fixture output must be outside the public site tree")
    if args.mode == "replay" and output == _LATEST.resolve():
        parser.error("Replay cannot replace the Live snapshot")
    if args.run_id and (output.name != "latest.json" or output.is_relative_to(_SITE.resolve())):
        parser.error("Stage to a fresh directory outside the site tree with --output DIRECTORY/latest.json")
    try:
        if args.validate:
            data = json.loads(args.validate.read_bytes())
            validate_snapshot(data)
        else:
            if args.at:
                require_utc_hour(args.at)
            code_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=_ROOT, text=True).strip()
            if args.run_id:
                health = stage_run(
                    lambda statuses: _live(code_sha, args.fixture, args.at, statuses),
                    output=output.parent, previous=args.previous, run_id=args.run_id,
                    kind="fixture" if args.fixture else "observations", run_url=args.run_url,
                )
                attempt = health["latest_attempt"]
                print(f"{attempt['outcome']} {attempt['run_id']} ({attempt['duration_ms']} ms)")
                # A handled error produces a complete last-good bundle. A caller may deploy it
                # before reporting the run as failed. All other errors exit 1 without a bundle.
                return 3 if attempt["outcome"] == "failed" else 0
            data = _live(code_sha, args.fixture, args.at) if args.mode == "live" else _replay(
                code_sha, args.wind_source or "synthetic"
            )
            write_snapshot(data, output)
    except (OSError, ValueError, ProviderError, subprocess.CalledProcessError) as error:
        # Provider errors contain safe source codes. Never emit upstream bodies or JSON parser context.
        parser.exit(1, f"Snapshot failed ({error if isinstance(error, ProviderError) else type(error).__name__}).\n")
    print(f"{data['snapshot_id']} {data['mode']} {data['state']} ({len(data['candidates'])} detections)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
