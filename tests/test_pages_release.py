import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from shutil import copytree, ignore_patterns

import pytest

from backend.app.health import stage_run
from backend.app.services.provider_http import ProviderError
from backend.app.snapshot_v2 import canonical, snapshot_id
from scripts import build_snapshot, build_v2, pages_release

SITE = Path("site")
FIXTURES = Path("tests/fixtures/live_ok")
HOUR = datetime(2024, 11, 4, 9, tzinfo=timezone.utc)
PAGES = "https://example.github.io/smoketrace-v2"
DAY = "2024-11-13"


@pytest.fixture(scope="module")
def season(tmp_path_factory):
    """One valid archive day and its index, built offline from the recorded regression inputs."""
    output = tmp_path_factory.mktemp("season")
    inputs = build_v2.Offline("tests/fixtures/snapshot_v2", "tests/fixtures/wind_grid")
    inputs.kind = "observations"  # Stands in for a provider build. The inputs stay recorded.
    target = datetime(2024, 11, 13, 9, tzinfo=timezone.utc)
    assert not build_v2.build_days(inputs, [target], output, code_sha="0" * 40,
                                   now=datetime(2026, 12, 1, tzinfo=timezone.utc), force=True)
    return output


@pytest.fixture
def site(season, tmp_path):
    # The committed season may be mid-build, so every test brings its own.
    root = copytree(SITE, tmp_path / "site", ignore=ignore_patterns("v2"))
    copytree(season, root / "data/v2")
    return root


def _edit_json(path, change):
    data = json.loads(path.read_bytes())
    change(data)
    path.write_bytes(canonical(data) + b"\n")


def _day_as(site, **changes):
    """Rewrite the day with valid identities, so only the changed field can be at fault."""
    path = site / f"data/v2/{DAY}.json"

    def change(data):
        data.update(changes)
        data["snapshot_id"] = snapshot_id(data)

    _edit_json(path, change)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    _edit_json(site / "data/v2/index.json", lambda index: index["days"][0].update(sha256=digest))


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    # Simulate live providers at the adapter boundary. No credential or network is required.
    monkeypatch.setattr(build_snapshot, "_now", lambda: HOUR)
    monkeypatch.setattr(build_snapshot.firms_client, "fetch_recent", lambda target, **kw:
                        build_snapshot.firms_client.parse_recent((FIXTURES / "fires.csv").read_bytes(), target))
    monkeypatch.setattr(build_snapshot.openmeteo_client, "fetch_wind", lambda target, **kw:
                        build_snapshot.openmeteo_client.parse_wind((FIXTURES / "wind.json").read_bytes(), target))
    output = tmp_path / "first"
    stage_run(lambda statuses: build_snapshot._live("0" * 40, None, None, statuses), output=output,
              previous=None, run_id="first", kind="observations", now=lambda: HOUR)
    return output


def _mock_pages(monkeypatch, health, latest):
    def read(url, headers, *, allow_missing=False):
        assert headers == {"Cache-Control": "no-cache", "Pragma": "no-cache"}
        assert allow_missing and "?state=" in url
        if "/data/health.json?" in url:
            return health
        assert "/data/latest.json?" in url
        return latest
    monkeypatch.setattr(pages_release, "_read", read)


def test_reads_prior_and_packages_recovery_without_touching_published_bytes(bundle, site, tmp_path, monkeypatch):
    previous = tmp_path / "previous"
    prior_health = (bundle / "health.json").read_bytes()
    prior_snapshot = (bundle / "latest.json").read_bytes()
    _mock_pages(monkeypatch, prior_health, prior_snapshot)
    assert pages_release.fetch_previous(PAGES, previous) == "previous"
    recovered = tmp_path / "recovered"

    def fail(statuses):
        statuses["open_meteo"] = "ok"
        raise ProviderError("firms", "http_503")

    health = stage_run(fail, output=recovered, previous=previous, run_id="retry", kind="observations",
                       now=lambda: HOUR)
    assert health["latest_attempt"]["outcome"] == "failed"
    (site / ".env").write_text("test-only")
    (site / "data/latest.json").write_text("stray build data")
    output = tmp_path / "artifact"
    files, size = pages_release.package(site, output, bundle=recovered)
    assert files == 15 and size > 0
    assert not (output / ".env").exists()
    assert (output / "data/latest.json").read_bytes() == prior_snapshot
    assert json.loads((output / "data/health.json").read_bytes())["latest_attempt"]["run_id"] == "retry"
    assert (bundle / "health.json").read_bytes() == prior_health


def test_bootstrap_requires_explicit_flag_and_no_prior_deployment(tmp_path, monkeypatch):
    _mock_pages(monkeypatch, None, None)
    with pytest.raises(ValueError, match="continuity"):
        pages_release.fetch_previous(PAGES, tmp_path / "state")
    monkeypatch.setattr(pages_release, "_github_items", lambda *args, **kwargs: [])
    assert pages_release.fetch_previous(PAGES, tmp_path / "state", bootstrap=True,
                                        repository="owner/repo", token="test-token") == "bootstrap"
    assert not (tmp_path / "state").exists()

    def history(path, token, **params):
        if path.endswith("/statuses"):
            return [{"state": "failure"}, {"state": "success"}]
        return [{"id": 5}]

    monkeypatch.setattr(pages_release, "_github_items", history)
    with pytest.raises(ValueError, match="already been published"):
        pages_release.fetch_previous(PAGES, tmp_path / "refused", bootstrap=True,
                                     repository="owner/repo", token="test-token")


def test_bootstrap_preserves_health_only_recovery(site, tmp_path, monkeypatch):
    def fail(statuses):
        raise ProviderError("open_meteo", "network_error")

    failed = tmp_path / "failed"
    stage_run(fail, output=failed, previous=None, run_id="first", kind="observations", now=lambda: HOUR)
    _mock_pages(monkeypatch, (failed / "health.json").read_bytes(), None)
    previous = tmp_path / "restored"
    assert pages_release.fetch_previous(PAGES, previous) == "previous"
    artifact = tmp_path / "artifact"
    assert pages_release.package(site, artifact, bundle=previous)[0] == 14
    assert not (artifact / "data/latest.json").exists()
    assert (artifact / "data/health.json").is_file()


def test_transient_or_mismatched_state_does_not_allow_new_bundle(bundle, tmp_path, monkeypatch):
    def unavailable(*args, **kwargs):
        raise ValueError("Release-state request failed with HTTP 503")

    monkeypatch.setattr(pages_release, "_read", unavailable)
    with pytest.raises(ValueError, match="503"):
        pages_release.fetch_previous(PAGES, tmp_path / "down", bootstrap=True)
    assert not (tmp_path / "down").exists()
    health = json.loads((bundle / "health.json").read_bytes())
    health["last_success"]["snapshot_id"] = "wrong"
    _mock_pages(monkeypatch, json.dumps(health).encode(), (bundle / "latest.json").read_bytes())
    with pytest.raises(ValueError, match="identities"):
        pages_release.fetch_previous(PAGES, tmp_path / "wrong", bootstrap=True)


def test_invalid_or_unexpected_release_files_are_rejected(site, tmp_path):
    replay = site / "data/replay/delhi-2024-era5-v1.json"
    replay.write_bytes(replay.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="checksum"):
        pages_release.package(site, tmp_path / "artifact")
    assert not (tmp_path / "artifact").exists()


def test_packages_only_listed_and_checked_season_files(site, tmp_path):
    (site / "data/v2/notes.json").write_text("stray")
    (site / "vendor/maplibre/stray.map").write_text("stray")
    artifact = tmp_path / "artifact"
    pages_release.package(site, artifact)
    assert sorted(p.name for p in (artifact / "data/v2").iterdir()) == [f"{DAY}.json", "index.json"]
    assert not (artifact / "data/replay").exists()
    assert not (artifact / "vendor/maplibre/stray.map").exists()
    for name in ("index.html", "app.js", "map.js", "data/research.json", "vendor/anek/anek-latin.woff2"):
        assert (artifact / name).is_file()


def test_a_site_without_a_season_still_packages(site, tmp_path):
    for path in (site / "data/v2").iterdir():
        path.unlink()
    (site / "data/v2").rmdir()
    pages_release.package(site, tmp_path / "artifact")
    assert not (tmp_path / "artifact/data/v2").exists()


def test_latest_is_published_only_when_valid(site, tmp_path):
    path = site / "data/v2/latest.json"
    path.write_bytes((site / f"data/v2/{DAY}.json").read_bytes())
    with pytest.raises(ValueError, match="wind model set|latest"):
        pages_release.package(site, tmp_path / "archive-file")
    path.write_bytes(b"{")
    with pytest.raises(ValueError):
        pages_release.package(site, tmp_path / "broken")

    recorded = tmp_path / "recorded"
    recorded.mkdir()
    (recorded / "fires.csv").write_bytes(Path("tests/fixtures/snapshot_v2/fires.csv").read_bytes())
    (recorded / "fixture.json").write_text(
        '{"product":"VIIRS_NOAA20_NRT","models":["gfs","icon","ecmwf"]}')
    inputs = build_v2.Offline(recorded, "tests/fixtures/wind_grid")
    inputs.kind = "observations"
    target = datetime(2024, 11, 13, 9, tzinfo=timezone.utc)
    data = build_v2.build_latest(inputs, target, code_sha="0" * 40, now=target, generated_at=target)
    path.write_bytes(canonical(data))
    pages_release.package(site, tmp_path / "artifact")
    assert (tmp_path / "artifact/data/v2/latest.json").read_bytes() == path.read_bytes()


def _tampered(site):
    path = site / f"data/v2/{DAY}.json"
    path.write_bytes(path.read_bytes() + b" ")


def _index(change):
    return lambda site: _edit_json(site / "data/v2/index.json", change)


@pytest.mark.parametrize(("damage", "message"), [
    (_tampered, "does not match"),
    (lambda site: _day_as(site, dataset_kind="fixture"), "observation"),
    (lambda site: _day_as(site, status="none_near"), "status"),
    (lambda site: (site / "data/v2/2024-11-14.json").write_text("{}"), "missing from the v2 index"),
    (lambda site: (site / f"data/v2/{DAY}.json").unlink(), "Missing or linked"),
    (lambda site: (site / "data/v2/index.json").unlink(), "Missing or linked"),
    (_index(lambda i: i.update(schema_version=1)), "Unsupported v2 index"),
    (_index(lambda i: i.update(default_date="2024-11-14")), "default date"),
    (_index(lambda i: i["days"][0].update(file="../../app.js")), "Invalid day entry"),
    (_index(lambda i: i["days"][0].update(date="x", file="x.json")), "Invalid day entry"),
    (_index(lambda i: i["days"].append(i["days"][0])), "Invalid day entry"),
    (_index(lambda i: i["days"][0].update(supported=1)), "does not match"),
    (_index(lambda i: i["days"][0].update(heat_sources=-1)), "does not match"),
])
def test_bad_season_files_stop_the_release(site, tmp_path, damage, message):
    damage(site)
    with pytest.raises(ValueError, match=message):
        pages_release.package(site, tmp_path / "artifact")
    assert not (tmp_path / "artifact").exists()


def test_a_linked_day_file_is_rejected(site, tmp_path, monkeypatch):
    linked = site / f"data/v2/{DAY}.json"
    real = Path.is_symlink
    # Creating a link needs a privilege on Windows, so the link check is simulated.
    monkeypatch.setattr(Path, "is_symlink", lambda path: path == linked or real(path))
    with pytest.raises(ValueError, match="Missing or linked"):
        pages_release.package(site, tmp_path / "artifact")


def test_artifact_budget(site, tmp_path, monkeypatch):
    monkeypatch.setattr(pages_release, "_ARTIFACT_LIMIT", 1000)
    with pytest.raises(ValueError, match="budget"):
        pages_release.package(site, tmp_path / "artifact")
