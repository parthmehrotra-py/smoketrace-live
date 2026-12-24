"""Build, validate and compare v2 snapshots: latest, one day, or a range of days."""

import argparse
import gzip
import hashlib
import json
import math
import re
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import monotonic, sleep

from backend.app.config import LIVE_TARGET, REFERENCE_TIME, require_utc_hour
from backend.app.models import influence, trajectory
from backend.app.models.ranking import rank_fires
from backend.app.services import firms_client, wind_grid
from backend.app.services.provider_http import ProviderError
from backend.app.snapshot import atomic_write, utc_text
from backend.app.snapshot_v2 import (
    FIRST_TARGET,
    MODEL_VERSION,
    SCHEMA_VERSION,
    canonical,
    heat_check,
    make_snapshot_v2,
    model_inputs,
    validate_snapshot_v2,
    write_snapshot_v2,
)

_ROOT = Path(__file__).resolve().parents[1]
_SITE = _ROOT / "site"
_OUTPUT = _SITE / "data/v2"
_HISTORY_AGE = timedelta(days=10)
# A day built sooner than this after its target may lack late detections or forecast runs.
_SETTLED_AGE = timedelta(hours=24)
_SEASON_MONTHS = ("10", "11")
# Target days one wind block can serve: 14 requested days, less the two a window reaches back.
_BLOCK_TARGETS = wind_grid.BLOCK_DAYS - 2
# Open-Meteo counts each of the 81 locations as a call and allows 600 a minute.
_WIND_SPACING_SECONDS = 81 * 60 / 600 + 0.4
_DAY_FILE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.json")
_TOP = 20


def _now():
    return datetime.now(timezone.utc)


def _code_sha():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=_ROOT, text=True).strip()


def models_for(target_at, now):
    return wind_grid.HISTORICAL_MODELS if now - target_at >= _HISTORY_AGE else wind_grid.LIVE_MODELS


class Online:
    """Fires and wind from the providers. spacing is the least time between wind requests."""

    kind = "observations"

    def __init__(self, spacing=0.0):
        self.spacing = spacing
        self._last_wind = None
        self._available = {}

    def _availability(self, product):
        if product not in self._available:
            self._available[product] = firms_client.data_availability(product)
        return self._available[product]

    def models(self, target_at, now, mode):
        return wind_grid.LIVE_MODELS if mode == "latest" else models_for(target_at, now)

    def product(self, target_at, mode):
        if mode == "latest":
            return firms_client.LIVE_PRODUCT
        return firms_client.choose_product(target_at, self._availability)

    def fires(self, target_at, mode):
        return firms_client.fetch_window(target_at, self.product(target_at, mode))

    def wind(self, model, first, last):
        if self._last_wind is not None:
            wait = self._last_wind + self.spacing - monotonic()
            if wait > 0:
                sleep(wait)
        self._last_wind = monotonic()
        return wind_grid.fetch_block(model, first, last)


class Offline:
    """Recorded inputs, no network.

    fixture.json names the fire product and the wind model set, fires.csv is in FIRMS format,
    and each model has <model>.json or .json.gz. A model without a file counts as failed.
    """

    kind = "fixture"

    def __init__(self, fires_dir, wind_dir=None):
        self.fires_dir = Path(fires_dir)
        self.wind_dir = Path(wind_dir or fires_dir)
        manifest = json.loads((self.fires_dir / "fixture.json").read_bytes())
        if not isinstance(manifest, dict) or set(manifest) != {"product", "models"}:
            raise ValueError("fixture.json needs exactly product and models")
        self._product = manifest["product"]
        sets = [
            group for group in (wind_grid.HISTORICAL_MODELS, wind_grid.LIVE_MODELS)
            if [m.key for m in group] == manifest["models"]
        ]
        if self._product not in firms_client.WINDOW_PRODUCTS or not sets:
            raise ValueError("fixture.json names an unknown product or model set")
        self._models = sets[0]

    def models(self, target_at, now, mode):
        return self._models

    def product(self, target_at, mode):
        return self._product

    def fires(self, target_at, mode):
        body = (self.fires_dir / "fires.csv").read_bytes()
        return firms_client.parse_window(body, target_at, self.product(target_at, mode))

    def wind(self, model, first, last):
        packed = self.wind_dir / f"{model.key}.json.gz"
        if packed.is_file():
            return gzip.decompress(packed.read_bytes())
        plain = self.wind_dir / f"{model.key}.json"
        if plain.is_file():
            return plain.read_bytes()
        raise ProviderError("open_meteo", "fixture_missing")


def _responses(inputs, models, first, last):
    """One body per model, or the error code of its failed request."""
    responses = {}
    for model in models:
        try:
            responses[model.key] = inputs.wind(model, first, last)
        except ProviderError as error:
            responses[model.key] = error.code
    return responses


def _warn_incomplete(name, data):
    if data["wind_failures"]:
        missing = ", ".join(f"{model} ({code})" for model, code in data["wind_failures"].items())
        print(f"WARNING {name} is incomplete: missing wind from {missing}")


def build_latest(inputs, target_at, *, code_sha, now, generated_at):
    batch = inputs.fires(target_at, "latest")
    models = inputs.models(target_at, now, "latest")
    ensemble = wind_grid.parse_ensemble(
        models, target_at, _responses(inputs, models, target_at, target_at),
    )
    return make_snapshot_v2(
        mode="latest", dataset_kind=inputs.kind, code_sha=code_sha, generated_at=generated_at,
        ensemble=ensemble, batch=batch,
    )


def plan_blocks(targets, models_of):
    """Group sorted targets that share a model set and fit in one wind request."""
    blocks = []
    for target in targets:
        models = models_of(target)
        if blocks:
            first_models, group = blocks[-1]
            if first_models == models and (target.date() - group[0].date()).days < _BLOCK_TARGETS:
                group.append(target)
                continue
        blocks.append((models, [target]))
    return blocks


def _read_day(path):
    """(snapshot, file bytes) for a valid archive file named for its target date, else None."""
    try:
        content = path.read_bytes()
        data = json.loads(content)
        validate_snapshot_v2(data)
    except (OSError, ValueError, RecursionError):
        return None
    if data["mode"] != "archive" or data["target_at"][:10] != path.stem:
        return None
    return data, content


def _entry(path, data, content):
    # With no fire near a path there is no finding to name an area for.
    top = data["areas"][0] if data["areas"] and data["status"] != "none_near" else None
    return {
        "date": path.stem, "target_at": data["target_at"], "status": data["status"],
        "supported": data["summary"]["supported"],
        "heat_sources": data["summary"]["heat_sources"],
        "top_area": None if top is None else {"district": top["district"], "country": top["country"]},
        "models": data["wind_models"], "failures": data["wind_failures"],
        "complete": not data["wind_failures"], "product": data["fire_product"],
        "snapshot_id": data["snapshot_id"], "sha256": hashlib.sha256(content).hexdigest(),
        "file": path.name,
    }


def default_date(days):
    """Most supported detections in the latest October-November season, else the latest year.

    Incomplete days count only when no day is complete. Ties go to the earlier day.
    """
    built = [day for day in days if day["status"] != "failed"]
    pool = [day for day in built if day["complete"]] or built
    if not pool:
        return None
    pool = [day for day in pool if day["date"][5:7] in _SEASON_MONTHS] or pool
    year = max(day["date"][:4] for day in pool)
    best = min((day for day in pool if day["date"].startswith(year)),
               key=lambda day: (-day["supported"], day["date"]))
    return best["date"]


def _old_failures(path):
    """{date: last failure} recorded in an existing index; nothing from an unreadable one."""
    found = {}
    try:
        for day in json.loads(path.read_bytes())["days"]:
            if day["status"] == "failed":
                failure = {"code": day["error"], "attempted_at": day["attempted_at"],
                           "hour": datetime.fromisoformat(day["target_at"]).hour}
            elif "last_failure" in day:
                failure = {key: day["last_failure"][key] for key in ("code", "attempted_at", "hour")}
            else:
                continue
            date.fromisoformat(day["date"])
            datetime.fromisoformat(failure["attempted_at"])
            if re.fullmatch(r"[A-Za-z0-9_]+", failure["code"]) and type(failure["hour"]) is int and 0 <= failure["hour"] < 24:
                found[day["date"]] = failure
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {}
    return found


class Index:
    """index.json for one output directory, rewritten after every change."""

    def __init__(self, output):
        self.output = output
        self.path = output / "index.json"
        self.public = output.is_relative_to(_SITE.resolve())
        self.failures = _old_failures(self.path)
        self.days = {}
        for path in sorted(output.glob("*.json")):
            if _DAY_FILE.fullmatch(path.name):
                self.refresh(path.stem)

    def refresh(self, name):
        """Take the day's entry from what is on disk now."""
        path = self.output / f"{name}.json"
        read = _read_day(path)
        if read is None:
            self.days.pop(name, None)
            return
        if self.public and read[0]["dataset_kind"] == "fixture":
            raise ValueError("Fixture files are not allowed in the public site tree")
        self.days[name] = _entry(path, *read)

    def listed(self):
        days = []
        for name in sorted(self.days.keys() | self.failures.keys()):
            failure = self.failures.get(name)
            if name in self.days:
                entry = self.days[name]
                days.append(entry if failure is None else {**entry, "last_failure": failure})
            else:
                days.append({
                    "date": name, "target_at": f"{name}T{failure['hour']:02d}:00:00Z",
                    "status": "failed", "error": failure["code"],
                    "attempted_at": failure["attempted_at"],
                })
        return days

    def write(self):
        days = self.listed()
        atomic_write(canonical({
            "schema_version": SCHEMA_VERSION, "model_version": MODEL_VERSION,
            "default_date": default_date(days), "days": days,
        }) + b"\n", self.path)


def rebuild_reason(path, target, inputs, now):
    """Why this day must be built, or None to keep the file."""
    if not path.is_file():
        return "not built"
    read = _read_day(path)
    if read is None:
        return "the file is invalid or holds another date"
    data = read[0]
    if data["target_at"] != utc_text(target):
        return "built for another hour"
    if data["dataset_kind"] != inputs.kind:
        return "holds another kind of data"
    if data["wind_failures"]:
        return "wind models are missing"
    if data["wind_models"] != [model.key for model in inputs.models(target, now, "archive")]:
        return "this date now calls for other wind models"
    if datetime.fromisoformat(data["generated_at"]) < target + _SETTLED_AGE:
        return "built less than 24 h after its target"
    product = inputs.product(target, "archive")
    if data["fire_product"] != product:
        return f"the fire product is now {product}"
    if data["heat_source_check"] != heat_check(target):
        return "the heat source check has changed"
    return None


def build_days(inputs, targets, output, *, code_sha, now, force):
    """Build one file per target. Return {date: error code} for the days that failed."""
    output = Path(output).resolve()
    index = Index(output)
    index.write()
    failed = {}

    def fail(target, error):
        # Provider errors carry safe codes; other messages may quote input or paths.
        code = error.code if isinstance(error, ProviderError) else type(error).__name__
        name = target.date().isoformat()
        failed[name] = code
        index.failures[name] = {"code": code, "attempted_at": utc_text(_now()), "hour": target.hour}
        index.refresh(name)
        index.write()
        print(f"{name} failed ({code})")

    needed = []
    for target in sorted(targets):
        name = target.date().isoformat()
        if not force:
            try:
                reason = rebuild_reason(output / f"{name}.json", target, inputs, now)
            except (OSError, ValueError, ProviderError) as error:
                fail(target, error)
                continue
            if reason is None:
                print(f"{name} kept")
                continue
            if reason != "not built":
                print(f"{name} rebuilding: {reason}")
        needed.append(target)

    for models, group in plan_blocks(needed, lambda t: inputs.models(t, now, "archive")):
        responses = None
        for target in group:
            name = target.date().isoformat()
            try:
                batch = inputs.fires(target, "archive")
                if responses is None:
                    responses = _responses(inputs, models, group[0], group[-1])
                ensemble = wind_grid.parse_ensemble(models, target, responses)
                data = make_snapshot_v2(
                    mode="archive", dataset_kind=inputs.kind, code_sha=code_sha,
                    # Fixture builds must repeat byte for byte.
                    generated_at=target + _SETTLED_AGE if inputs.kind == "fixture" else _now(),
                    ensemble=ensemble, batch=batch,
                )
                # Unlist the day before replacing its file, so no interruption leaves a stale hash.
                if index.days.pop(name, None) is not None:
                    index.write()
                write_snapshot_v2(data, output / f"{name}.json")
            except (OSError, ValueError, ProviderError) as error:
                fail(target, error)
            else:
                index.failures.pop(name, None)
                index.refresh(name)
                index.write()
                print(f"{name} {data['status']} ({data['summary']['supported']} supported)")
                _warn_incomplete(name, data)
    return failed


def compare_rankings(ensemble, fires):
    """Overlap of the v1 and v2 top 20 on the same detections.

    v1 gets the single wind it was designed for: ERA5 10 m at the target point and hour.
    """
    grid = ensemble.grids.get("era5")
    if grid is None:
        raise ValueError("Comparison needs the ERA5 grid")
    u, v = trajectory.interpolate((grid.u10, grid.v10), len(grid.hours) - 1, *LIVE_TARGET)
    wind = {"speed_ms": math.hypot(u, v), "dir_deg": math.degrees(math.atan2(u, v)) % 360}
    target = dict(zip(("lat", "lon"), LIVE_TARGET, strict=True))
    hours = (ensemble.target_at - REFERENCE_TIME).total_seconds() / 3600
    old = rank_fires(fires, wind, target, hours)[:_TOP]
    new = influence.score_fires(ensemble, model_inputs(fires)).fires
    passing = {fire.id: fire.models_passing for fire in new}
    old_ids = [row["fire_id"] for row in old]
    new_ids = [fire.id for fire in new[:_TOP]]
    return {
        "target_at": ensemble.target_at.isoformat().replace("+00:00", "Z"),
        "detections": len(fires), "compared": len(old_ids),
        "v1_wind": {"speed_ms": round(wind["speed_ms"], 2), "towards_deg": round(wind["dir_deg"], 1)},
        "overlap": len(set(old_ids) & set(new_ids)),
        "v1_top_passed_by_no_model": sum(not passing[i] for i in old_ids),
        "v1_top": old_ids, "v2_top": new_ids,
    }


def _date(text):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        raise argparse.ArgumentTypeError("use YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError("not a calendar date") from None


def _target(day, hour, now):
    target = datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)
    if target < FIRST_TARGET:
        raise ValueError("Dates before 2020-01-01 are not supported")
    if target > now:
        raise ValueError("Target time is in the future")
    return target


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    output = argparse.ArgumentParser(add_help=False)
    output.add_argument("--output", type=Path, help="Output directory (default site/data/v2)")
    offline = argparse.ArgumentParser(add_help=False)
    offline.add_argument("--fixture", type=Path, help="Directory of recorded inputs; no network")
    offline.add_argument("--wind", type=Path, help="Recorded wind directory, if not --fixture")
    hour = argparse.ArgumentParser(add_help=False)
    hour.add_argument("--hour", type=int, default=9, choices=range(24), metavar="0-23")

    latest = commands.add_parser("latest", parents=[output, offline])
    latest.add_argument("--at", type=datetime.fromisoformat, help="Target hour of a fixture")
    day = commands.add_parser("day", parents=[output, offline, hour])
    day.add_argument("date", type=_date)
    days = commands.add_parser("range", parents=[output, offline, hour])
    days.add_argument("start", type=_date)
    days.add_argument("end", type=_date)
    days.add_argument("--force", action="store_true", help="Rebuild days that are already valid")
    commands.add_parser("validate").add_argument("path", type=Path)
    compare = commands.add_parser("compare", parents=[offline, hour])
    compare.add_argument("date", type=_date)
    return parser


def _run(args, parser):
    if args.command == "validate":
        data = json.loads(args.path.read_bytes())
        validate_snapshot_v2(data)
        print(f"{data['snapshot_id']} {data['mode']} {data['status']}")
        return 0
    if args.wind and not args.fixture:
        parser.error("--wind requires --fixture")
    now = _now()
    if args.command == "compare":
        if not args.fixture:
            parser.error("compare requires --fixture")
        inputs = Offline(args.fixture, args.wind)
        target = _target(args.date, args.hour, now)
        models = inputs.models(target, now, "archive")
        ensemble = wind_grid.parse_ensemble(models, target, _responses(inputs, models, target, target))
        fires = inputs.fires(target, "archive").fires
        print(json.dumps(compare_rankings(ensemble, fires), indent=2, sort_keys=True))
        return 0

    output = (args.output or _OUTPUT).resolve()
    if args.fixture and output.is_relative_to(_SITE.resolve()):
        parser.error("Fixture output must be outside the public site tree")
    if args.command == "latest":
        if bool(args.at) != bool(args.fixture):
            parser.error("--at and --fixture go together for latest")
        target = args.at or now.replace(minute=0, second=0, microsecond=0)
        require_utc_hour(target)
        _target(target.date(), target.hour, now)
        targets = []
    else:
        start = args.date if args.command == "day" else args.start
        end = args.date if args.command == "day" else args.end
        if end < start:
            parser.error("END is before START")
        _target(start, args.hour, now)
        _target(end, args.hour, now)
        targets = [
            _target(start + timedelta(days=i), args.hour, now) for i in range((end - start).days + 1)
        ]

    if args.fixture:
        inputs = Offline(args.fixture, args.wind)
    else:
        # A missing key stops the run before any request, including wind.
        firms_client.require_key()
        inputs = Online(_WIND_SPACING_SECONDS if args.command == "range" else 0.0)
    code_sha = _code_sha()
    if args.command == "latest":
        data = build_latest(inputs, target, code_sha=code_sha, now=now,
                            generated_at=target if args.fixture else _now())
        write_snapshot_v2(data, output / "latest.json")
        print(f"{data['snapshot_id']} latest {data['status']} ({data['summary']['detections']} detections)")
        _warn_incomplete("latest", data)
        return 0
    failed = build_days(
        inputs, targets, output, code_sha=code_sha, now=now,
        force=args.command == "day" or args.force,
    )
    if failed:
        print(f"{len(failed)} of {len(targets)} days failed")
    return 1 if failed else 0


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        return _run(args, parser)
    except (OSError, ValueError, ProviderError, subprocess.CalledProcessError) as error:
        # Never print upstream bodies, paths or parser context.
        safe = str(error) if isinstance(error, ProviderError) else type(error).__name__
        if type(error) is ValueError:
            safe = f"ValueError: {error}"
        parser.exit(1, f"Build failed ({safe}).\n")


if __name__ == "__main__":
    raise SystemExit(main())
