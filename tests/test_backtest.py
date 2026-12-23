import json
from pathlib import Path

import pytest

from backend.app.config import LIVE_TARGET
from backend.app.models.plume import concentration
from scripts.backtest import _comparisons, _ranks, _utc, main, run

MANIFEST = Path("evaluation/episodes.json")


def test_fixture_arrival_day_warmup_calm_and_coverage():
    rows, report = run(MANIFEST)
    warmup, active, slow, quiet, missing = rows
    assert warmup["utc_day"] == "2024-11-04"
    assert warmup["fire_count"] == 0 and warmup["total_frp_mw"] == 0
    assert warmup["transport_relative"] == pytest.approx(concentration(29, 77.209, 12, 10, 180, *LIVE_TARGET))
    assert warmup["pm25_ug_m3"] == 12 and warmup["valid_pm_hours"] == 18
    assert active["fire_count"] == 2
    assert active["total_frp_mw"] == 29
    assert active["transport_relative"] == pytest.approx(warmup["transport_relative"] * 2)
    assert slow["transport_relative"] == quiet["transport_relative"] == 0
    assert missing["exclusions"] == ["fire_coverage", "pm_coverage"]
    assert missing["fire_count"] is missing["pm25_ug_m3"] is None
    counts = report["episodes"]["synthetic-midnight"]
    assert counts["calm_detections"] == counts["beyond_horizon"] == 1
    assert report["pooled_descriptive"]["matched_days"] == 4


def test_timestamp_and_statistics_edges():
    assert _utc("2024-11-05T02:30:00+05:30").isoformat() == "2024-11-04T21:00:00+00:00"
    with pytest.raises(ValueError, match="timezone"):
        _utc("2024-11-04T00:00:00")
    assert _ranks([1, 3, 1, 8]) == [1.5, 3, 1.5, 4]
    rows = [{"exclusions": [], "pm25_ug_m3": x, "fire_count": 1, "total_frp_mw": x,
             "transport_relative": -x} for x in (1, 2, 3)]
    stats = _comparisons(rows)["statistics"]
    assert stats["fire_count"] == {"n": 3, "pearson": None, "spearman": None}
    assert stats["total_frp_mw"]["pearson"] == 1
    assert stats["transport_relative"]["spearman"] == -1
    assert _comparisons(rows[:2])["statistics"]["total_frp_mw"]["pearson"] is None


def test_checksums_approval_and_reproducibility(tmp_path):
    for name in ("a", "b"):
        assert main(["--manifest", str(MANIFEST), "--verify-inputs", "--output", str(tmp_path / name)]) == 0
    for name in ("daily.csv", "report.json"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()

    manifest = json.loads(MANIFEST.read_bytes())
    manifest["kind"] = "ground_station"
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="approved"):
        run(path)
    manifest["kind"] = "synthetic_fixture"
    (tmp_path / "fixtures").mkdir()
    (tmp_path / "fixtures/fires.csv").write_text("modified bytes")
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="checksum"):
        run(path)
