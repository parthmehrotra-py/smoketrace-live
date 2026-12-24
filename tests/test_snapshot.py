import json
from pathlib import Path
from shutil import copytree

import pytest

from backend.app import snapshot
from backend.app.snapshot import validate_snapshot, write_snapshot
from scripts.build_snapshot import main

FIXTURE = Path(__file__).parent / "fixtures/live_ok"
AT = "2024-11-04T09:00:00Z"


def _build(fixture, output):
    return main(["--mode", "live", "--fixture", str(fixture), "--at", AT, "--output", str(output)])


def test_fixture_is_deterministic_and_bad_second_build_leaves_old_bytes(tmp_path):
    fixture = copytree(FIXTURE, tmp_path / "fixture")
    out = tmp_path / "latest.json"
    assert _build(fixture, out) == 0
    previous = out.read_bytes()
    assert _build(fixture, out) == 0 and previous == out.read_bytes()
    assert main(["--validate", str(out)]) == 0
    data = json.loads(previous)
    assert data["dataset_kind"] == "fixture"
    assert data["stale_after"] == "2024-11-04T15:00:00Z"
    assert data["wind"]["towards_deg"] == 135
    assert data["sources"]["fires"]["counts"]["accepted"] == 2
    assert data["state"] == "active"
    (fixture / "fires.csv").write_text("Invalid MAP_KEY")
    with pytest.raises(SystemExit) as error:
        _build(fixture, out)
    assert error.value.code == 1
    assert out.read_bytes() == previous


def test_empty_firms_produces_a_quiet_snapshot(tmp_path):
    fixture = copytree(FIXTURE, tmp_path / "fixture")
    csv = fixture / "fires.csv"
    csv.write_text(csv.read_text().splitlines()[0] + "\n")
    out = tmp_path / "quiet.json"
    assert _build(fixture, out) == 0
    data = json.loads(out.read_bytes())
    assert data["state"] == "quiet" and data["candidates"] == []
    assert data["sources"]["fires"]["newest_detection_at"] is None


def test_fixture_cannot_write_to_site():
    with pytest.raises(SystemExit) as error:
        _build(FIXTURE, Path("site/data/latest.json"))
    assert error.value.code == 2


@pytest.mark.parametrize(("field", "value"), [("schema_version", 2), ("state", "quiet"), ("snapshot_id", "edited")])
def test_invalid_contract_is_rejected_before_writing(field, value, tmp_path):
    out = tmp_path / "latest.json"
    assert _build(FIXTURE, out) == 0
    previous = out.read_bytes()
    data = json.loads(previous)
    data[field] = value
    with pytest.raises(ValueError):
        write_snapshot(data, out)
    assert out.read_bytes() == previous


def test_non_finite_json_is_rejected(tmp_path):
    out = tmp_path / "latest.json"
    assert _build(FIXTURE, out) == 0
    data = json.loads(out.read_bytes())
    data["candidates"][0]["frp_mw"] = float("nan")
    with pytest.raises(ValueError, match="Invalid frp_mw"):
        validate_snapshot(data)


@pytest.mark.parametrize("blocked", [1, 6, 7])
def test_atomic_write_waits_for_a_file_another_program_has_open(tmp_path, monkeypatch, blocked):
    output = tmp_path / "index.json"
    output.write_bytes(b"old")
    replace, calls, waits = snapshot.os.replace, [], []

    def busy(source, target):
        calls.append(target)
        if len(calls) <= blocked:
            raise PermissionError("in use")
        replace(source, target)

    monkeypatch.setattr(snapshot.os, "replace", busy)
    monkeypatch.setattr(snapshot.time, "sleep", waits.append)
    if blocked == 7:
        with pytest.raises(PermissionError):
            snapshot.atomic_write(b"new", output)
    else:
        snapshot.atomic_write(b"new", output)
    assert output.read_bytes() == (b"old" if blocked == 7 else b"new")
    assert len(waits) == min(blocked, 6)
    assert list(tmp_path.iterdir()) == [output]
