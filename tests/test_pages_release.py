import json
from datetime import datetime, timezone
from pathlib import Path
from shutil import copytree

import pytest

from backend.app.health import stage_run
from backend.app.services.provider_http import ProviderError
from scripts import build_snapshot, pages_release

SITE = Path("site")
FIXTURES = Path("tests/fixtures/live_ok")
HOUR = datetime(2024, 11, 4, 9, tzinfo=timezone.utc)
PAGES = "https://example.github.io/smoketrace-v2"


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


def test_reads_prior_and_packages_recovery_without_touching_published_bytes(bundle, tmp_path, monkeypatch):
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
    site = copytree(SITE, tmp_path / "site")
    (site / ".env").write_text("test-only")
    (site / "data/latest.json").write_text("stray build data")
    output = tmp_path / "artifact"
    files, size = pages_release.package(site, output, bundle=recovered)
    assert files == 21 and size > 0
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


def test_bootstrap_preserves_health_only_recovery(tmp_path, monkeypatch):
    def fail(statuses):
        raise ProviderError("open_meteo", "network_error")

    failed = tmp_path / "failed"
    stage_run(fail, output=failed, previous=None, run_id="first", kind="observations", now=lambda: HOUR)
    _mock_pages(monkeypatch, (failed / "health.json").read_bytes(), None)
    previous = tmp_path / "restored"
    assert pages_release.fetch_previous(PAGES, previous) == "previous"
    artifact = tmp_path / "artifact"
    assert pages_release.package(SITE, artifact, bundle=previous)[0] == 20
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


def test_invalid_or_unexpected_release_files_are_rejected(tmp_path):
    site = copytree(SITE, tmp_path / "source")
    replay = site / "data/replay/delhi-2024-era5-v1.json"
    replay.write_bytes(replay.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="checksum"):
        pages_release.package(site, tmp_path / "artifact")
    assert not (tmp_path / "artifact").exists()
