import json
from pathlib import Path
from shutil import copytree

import pytest

from scripts.build_snapshot import main

FIXTURE = Path("tests/fixtures/live_ok")
AT = "2024-11-04T09:00:00Z"


def _stage(out, fixture=FIXTURE, *, previous=None, run_id="run-1", target_at=AT):
    prior = ["--bootstrap"] if previous is None else ["--previous", str(previous)]
    return main(["--mode", "live", "--at", target_at, "--fixture", str(fixture),
                 "--output", str(out / "latest.json"), "--run-id", run_id, *prior])


def test_recovery_from_clean_runner_and_failed_packaging_publish(tmp_path):
    first, failed, quiet, recovered = [tmp_path / name for name in ("first", "failed", "quiet", "recovered")]
    assert _stage(first) == 0
    frozen = (first / "latest.json").read_bytes()
    broken = copytree(FIXTURE, tmp_path / "broken")
    (broken / "wind.json").write_text("{}")
    assert _stage(failed, broken, previous=first, run_id="run-2") == 3
    assert (failed / "latest.json").read_bytes() == frozen
    report = json.loads((failed / "health.json").read_bytes())
    assert report["latest_attempt"]["sources"] == {"firms": "unattempted", "open_meteo": "invalid"}
    # Simulate a failed deployment by leaving first as the canonical directory.
    assert len(json.loads((first / "health.json").read_bytes())["recent_attempts"]) == 1
    empty = copytree(FIXTURE, tmp_path / "empty")
    csv = empty / "fires.csv"
    csv.write_text(csv.read_text().splitlines()[0] + "\n")
    assert _stage(quiet, empty, previous=failed, run_id="run-3") == 0
    assert json.loads((quiet / "latest.json").read_bytes())["state"] == "quiet"
    assert _stage(recovered, previous=quiet, run_id="run-3") == 0
    result = json.loads((recovered / "health.json").read_bytes())
    assert [item["run_id"] for item in result["recent_attempts"]] == ["run-1", "run-2", "run-3"]
    assert result["latest_attempt"]["counts"]["accepted"] == 2
    assert json.loads((recovered / "latest.json").read_bytes())["state"] == "active"


def test_bootstrap_failure_and_invalid_prior(tmp_path):
    fixture = copytree(FIXTURE, tmp_path / "fixture")
    (fixture / "fires.csv").write_text("invalid")
    failed = tmp_path / "failed"
    assert _stage(failed, fixture) == 3
    assert not (failed / "latest.json").exists()
    assert json.loads((failed / "health.json").read_bytes())["last_success"] is None
    assert _stage(tmp_path / "recovered", previous=failed, run_id="run-2") == 0
    (failed / "health.json").write_text("{}")
    with pytest.raises(SystemExit) as error:
        _stage(tmp_path / "refused", previous=failed)
    assert error.value.code == 1 and not (tmp_path / "refused").exists()


def test_older_valid_snapshot_is_refused(tmp_path):
    first = tmp_path / "first"
    assert _stage(first) == 0
    fixture = copytree(FIXTURE, tmp_path / "older")
    wind = fixture / "wind.json"
    wind.write_text(wind.read_text(encoding="utf-8").replace("T09:00", "T08:00"), encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        _stage(tmp_path / "refused", fixture, previous=first, run_id="run-2", target_at="2024-11-04T08:00:00Z")
    assert error.value.code == 1 and not (tmp_path / "refused").exists()
