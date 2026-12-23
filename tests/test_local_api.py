import json

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from scripts.build_snapshot import main


@pytest.mark.parametrize(("wind", "source"), [("synthetic", "bundled synthetic"), ("era5", "bundled ERA5")])
def test_replay_snapshot_matches_local_api(wind, source, tmp_path):
    out = tmp_path / "replay.json"
    assert main(["--mode", "replay", "--wind-source", wind, "--output", str(out)]) == 0
    snapshot = json.loads(out.read_bytes())
    with TestClient(app) as client:
        response = client.get("/api/demo-case", params={"wind_source": wind})
    assert response.status_code == 200
    assert snapshot["mode"] == "replay"
    assert snapshot["dataset_kind"] == "synthetic"
    assert snapshot["sources"]["wind"]["provider"] == source
    assert snapshot["sources"]["fires"]["provider"] == "bundled synthetic"
    assert [(x["id"], x["total"]) for x in snapshot["candidates"]] == [
        (x["fire_id"], round(x["confidence"] * 100, 1)) for x in response.json()["candidates"]
    ]
