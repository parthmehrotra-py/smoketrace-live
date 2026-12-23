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

_LIMIT = 20 * 1024 * 1024
_STATIC = (
    "index.html", "style.css", "app.js", "data/research.json",
    "vendor/motion/motion.js", "vendor/motion/LICENSE.md",
    "vendor/barlow/display.woff2", "vendor/barlow/LICENSE.txt",
    "data/replay/manifest.json", "data/replay/delhi-2024-era5-v1.json",
    "vendor/leaflet/LICENSE", "vendor/leaflet/leaflet.css", "vendor/leaflet/leaflet.js",
    "vendor/leaflet/leaflet.js.map", "vendor/leaflet/images/layers-2x.png",
    "vendor/leaflet/images/layers.png", "vendor/leaflet/images/marker-icon-2x.png",
    "vendor/leaflet/images/marker-icon.png", "vendor/leaflet/images/marker-shadow.png",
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


def package(site, output, *, bundle=None):
    site, output = Path(site), Path(output)
    if output.exists():
        raise ValueError("Use a new output directory for the Pages artifact")
    files = {name: _regular_file(site, name) for name in _STATIC}
    replay = files["data/replay/delhi-2024-era5-v1.json"].read_bytes()
    manifest = json.loads(files["data/replay/manifest.json"].read_bytes())
    case = json.loads(replay)
    validate_snapshot(case)
    if (case["mode"] != "replay" or manifest["sha256"] != hashlib.sha256(replay).hexdigest()
            or manifest["file"] != "delhi-2024-era5-v1.json" or manifest["snapshot_id"] != case["snapshot_id"]):
        raise ValueError("Committed Replay does not match its checksum manifest")
    if bundle is not None:
        bundle = Path(bundle)
        files["data/health.json"] = _regular_file(bundle, "health.json")
        if (bundle / "latest.json").exists():
            files["data/latest.json"] = _regular_file(bundle, "latest.json")
        read_live_bundle(bundle)
    total = sum(path.stat().st_size for path in files.values())
    if total > _LIMIT:
        raise ValueError("Artifact exceeds the 20 MiB release budget")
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
    source.add_argument("--preview", action="store_true", help="Local preview with Replay and no Live data")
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
