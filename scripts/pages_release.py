"""Validate previous Pages state and assemble an allowlisted static release."""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from shutil import copyfile
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from backend.app.health import read_live_bundle
from backend.app.snapshot import atomic_write, validate_snapshot
from backend.app.snapshot_v2 import MODEL_VERSION, SCHEMA_VERSION, validate_snapshot_v2

_LIMIT = 20 * 1024 * 1024
# A full season is 61 day files of about 0.4 MB each, plus the map library and fonts.
_ARTIFACT_LIMIT = 64 * 1024 * 1024
_DAY_FILE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.json")
# The replay files are checked below but no page reads them, so they are not published.
_STATIC = (
    "index.html", "style.css", "app.js", "map.js", "data/research.json",
    "vendor/maplibre/maplibre-gl-csp.js", "vendor/maplibre/maplibre-gl-csp-worker.js",
    "vendor/maplibre/maplibre-gl.css", "vendor/maplibre/LICENSE.txt",
    "vendor/anek/anek-latin.woff2", "vendor/anek/LICENSE.txt",
)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read(url, headers, *, allow_missing=False):
    request = Request(url, headers={"User-Agent": "SmokeTrace-Pages/1", **headers})
    try:
        with build_opener(_NoRedirect).open(request, timeout=15) as response:
            if response.status != 200:
                raise ValueError("Unexpected release-state HTTP status")
            data = response.read(_LIMIT + 1)
    except HTTPError as error:
        if allow_missing and error.code == 404:
            return None
        raise ValueError(f"Release-state request failed with HTTP {error.code}") from None
    if len(data) > _LIMIT:
        raise ValueError("Release-state response exceeds the size limit")
    return data


def _pages_base(base_url):
    url = urlsplit(base_url)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.port not in (None, 443) or url.query or url.fragment):
        raise ValueError("Expected a canonical HTTPS Pages base URL")
    return base_url.rstrip("/")


def _github_items(path, token, **params):
    for page in range(1, 101):
        query = urlencode({**params, "page": page, "per_page": 100})
        raw = _read(f"https://api.github.com/{path}?{query}", {
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        items = json.loads(raw)
        if not isinstance(items, list):
            raise ValueError("Invalid GitHub deployment history")
        yield from items
        if len(items) < 100:
            return
    raise ValueError("Cannot verify the complete deployment history")


def verify_never_deployed(repository, token):
    """Prove bootstrap is safe using the approved environment's deployment history."""
    if not repository or not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repository) or not token:
        raise ValueError("Bootstrap requires the current GitHub repository and a read-only deployment token")
    api = f"repos/{repository}/deployments"
    for deployment in _github_items(api, token, environment="github-pages"):
        identifier = deployment["id"]
        if type(identifier) is not int or identifier <= 0:
            raise ValueError("Invalid deployment identifier")
        statuses = list(_github_items(f"{api}/{identifier}/statuses", token))
        if not statuses or statuses[0]["state"] not in ("failure", "error"):
            raise ValueError("Bootstrap refused because a Pages deployment exists or is unresolved")
        if any(item["state"] in ("success", "inactive") for item in statuses):
            raise ValueError("Bootstrap refused because Pages has already been published")


def fetch_previous(base_url, output, *, bootstrap=False, repository=None, token=None):
    """Retrieve and validate the last published pair with a cache-busting read."""
    base = _pages_base(base_url)
    output = Path(output)
    if output.exists():
        raise ValueError("Use a new directory for previous Pages files")
    nonce = uuid4().hex
    headers = {"Cache-Control": "no-cache", "Pragma": "no-cache"}
    health = _read(f"{base}/data/health.json?state={nonce}", headers, allow_missing=True)
    snapshot = _read(f"{base}/data/latest.json?state={nonce}", headers, allow_missing=True)
    if health is None:
        if snapshot is not None or not bootstrap:
            raise ValueError("Published health is missing. Cannot establish continuity")
        verify_never_deployed(repository, token)
        return "bootstrap"

    # Only this temporary copy is written. The caller may proceed after validation.
    atomic_write(health, output / "health.json")
    if snapshot is not None:
        atomic_write(snapshot, output / "latest.json")
    read_live_bundle(output)
    return "previous"


def _regular_file(root, name):
    path = root / name
    if path.resolve() != root.resolve() / name or path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or linked release file: {name}")
    return path


def _v2_snapshot(path, mode):
    content = path.read_bytes()
    data = json.loads(content)
    validate_snapshot_v2(data)
    if data["mode"] != mode or data["dataset_kind"] != "observations":
        raise ValueError(f"Not a published {mode} observation file: {path.name}")
    return data, content


def _season_files(site):
    """The v2 index, the day files it lists and latest.json when present, all checked."""
    root = site / "data/v2"
    if not root.exists() and not root.is_symlink():
        return {}
    files = {"data/v2/index.json": _regular_file(site, "data/v2/index.json")}
    index = json.loads(files["data/v2/index.json"].read_bytes())
    if index["schema_version"] != SCHEMA_VERSION or index["model_version"] != MODEL_VERSION:
        raise ValueError("Unsupported v2 index")
    built = {}
    for day in index["days"]:
        if day["status"] == "failed":
            continue
        name = f"{day['date']}.json"
        if not _DAY_FILE.fullmatch(name) or day["file"] != name or day["date"] in built:
            raise ValueError("Invalid day entry in the v2 index")
        built[day["date"]] = day
    if index["default_date"] not in built:
        raise ValueError("The default date is not a built day in the v2 index")
    unlisted = sorted(p.name for p in root.iterdir() if _DAY_FILE.fullmatch(p.name) and p.stem not in built)
    if unlisted:
        raise ValueError(f"Day files missing from the v2 index: {', '.join(unlisted)}")
    for date, day in built.items():
        path = _regular_file(site, f"data/v2/{date}.json")
        data, content = _v2_snapshot(path, "archive")
        if (hashlib.sha256(content).hexdigest() != day["sha256"] or data["target_at"][:10] != date
                or data["target_at"] != day["target_at"] or data["status"] != day["status"]
                or data["summary"]["supported"] != day["supported"]
                or data["summary"].get("heat_sources") != day.get("heat_sources")):
            raise ValueError(f"Day file does not match the v2 index: {date}")
        files[f"data/v2/{date}.json"] = path
    latest = root / "latest.json"
    if latest.exists() or latest.is_symlink():
        files["data/v2/latest.json"] = _regular_file(site, "data/v2/latest.json")
        _v2_snapshot(latest, "latest")
    return files


def package(site, output, *, bundle=None):
    site, output = Path(site), Path(output)
    if output.exists():
        raise ValueError("Use a new output directory for the Pages artifact")
    files = {name: _regular_file(site, name) for name in
             (*_STATIC, "data/replay/manifest.json", "data/replay/delhi-2024-era5-v1.json")}
    replay = files["data/replay/delhi-2024-era5-v1.json"].read_bytes()
    manifest = json.loads(files["data/replay/manifest.json"].read_bytes())
    case = json.loads(replay)
    validate_snapshot(case)
    if (case["mode"] != "replay" or manifest["sha256"] != hashlib.sha256(replay).hexdigest()
            or manifest["file"] != "delhi-2024-era5-v1.json" or manifest["snapshot_id"] != case["snapshot_id"]):
        raise ValueError("Committed Replay does not match its checksum manifest")
    for name in ("data/replay/manifest.json", "data/replay/delhi-2024-era5-v1.json"):
        del files[name]
    files |= _season_files(site)
    if bundle is not None:
        bundle = Path(bundle)
        files["data/health.json"] = _regular_file(bundle, "health.json")
        if (bundle / "latest.json").exists():
            files["data/latest.json"] = _regular_file(bundle, "latest.json")
        read_live_bundle(bundle)
    total = sum(path.stat().st_size for path in files.values())
    if total > _ARTIFACT_LIMIT:
        raise ValueError("Artifact exceeds the 64 MiB release budget")
    for name, path in files.items():
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        copyfile(path, destination)
    return len(files), total


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prior = commands.add_parser("prior")
    prior.add_argument("--base-url", required=True)
    prior.add_argument("--output", type=Path, required=True)
    prior.add_argument("--bootstrap", action="store_true")
    prepare = commands.add_parser("package")
    prepare.add_argument("--site", type=Path, default=Path("site"))
    prepare.add_argument("--output", type=Path, required=True)
    source = prepare.add_mutually_exclusive_group(required=True)
    source.add_argument("--bundle", type=Path)
    source.add_argument("--preview", action="store_true", help="Local preview with no v1 Live bundle")
    args = parser.parse_args(argv)
    try:
        if args.command == "prior":
            print(fetch_previous(args.base_url, args.output, bootstrap=args.bootstrap,
                                 repository=os.environ.get("GITHUB_REPOSITORY"),
                                 token=os.environ.get("GITHUB_TOKEN")))
        else:
            count, size = package(args.site, args.output, bundle=args.bundle)
            print(f"Prepared {count} files ({size} bytes)")
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(1, f"Pages preparation failed: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
