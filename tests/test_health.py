from pathlib import Path

import pytest

from backend.app.health import stage_run, validate_health
from backend.app.services.provider_http import ProviderError


def test_timeout_and_bounded_recent_history(tmp_path):
    def timeout(sources):
        sources["open_meteo"] = "ok"
        raise ProviderError("firms", "network_error")

    previous = None
    for number in range(57):
        output = tmp_path / str(number)
        health = stage_run(timeout, output=output, previous=previous, run_id=f"run-{number}", kind="fixture")
        previous = output
    validate_health(health, None)
    assert len(health["recent_attempts"]) == 56
    assert health["recent_attempts"][0]["run_id"] == "run-1"
    assert health["latest_attempt"]["failure_code"] == "firms_network_error"
    assert health["latest_attempt"]["sources"] == {"firms": "unavailable", "open_meteo": "ok"}
    assert not (Path(previous) / "latest.json").exists()
    health["last_success"] = {"snapshot_id": "not-present"}
    with pytest.raises(ValueError, match="identities"):
        validate_health(health, None)


def test_run_link_cannot_expose_query_tokens(tmp_path):
    with pytest.raises(ValueError, match="run link"):
        stage_run(None, output=tmp_path / "out", previous=None, run_id="run-1", kind="fixture",
                  run_url="https://github.com/example/example/actions/runs/123?secret=value")
