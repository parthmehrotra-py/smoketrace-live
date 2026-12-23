import hashlib
import json
from pathlib import Path

from backend.app.snapshot import validate_snapshot
from scripts.build_snapshot import _replay


def test_committed_replay_matches_manifest_and_can_be_reproduced():
    directory = Path(__file__).resolve().parents[1] / "site/data/replay"
    manifest = json.loads((directory / "manifest.json").read_bytes())
    payload = (directory / manifest["file"]).read_bytes()
    assert hashlib.sha256(payload).hexdigest() == manifest["sha256"]
    data = json.loads(payload)
    assert data["snapshot_id"] == manifest["snapshot_id"]
    validate_snapshot(data)
    rebuilt = _replay(data["code_sha"], "era5")
    for key in ("target_at", "target", "bbox", "wind", "candidates"):
        assert rebuilt[key] == data[key]
    assert data["sources"]["fires"]["provider"] == "bundled synthetic"
    assert data["sources"]["wind"]["provider"] == "bundled ERA5"
