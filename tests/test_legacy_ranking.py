import json
from pathlib import Path

import pytest

from backend.app.models.plume import plausibility_score
from backend.app.routers import attribution

_GOLDEN = json.loads((Path(__file__).parent / "fixtures/legacy_ranking.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", _GOLDEN["cases"], ids=str)
def test_original_ranking(case, monkeypatch):
    fixture = _GOLDEN["cases"][case]
    fires, wind = fixture["fires"], fixture["wind"]
    monkeypatch.setattr(attribution, "_get_data", lambda *args: (fires, wind, "fixture"))
    request = attribution.AttributeRequest(**_GOLDEN["request"])
    target = {"lat": request.target_lat, "lon": request.target_lon}
    for fire, expected in zip(fires, fixture["raw_concentrations"], strict=True):
        _, breakdown = plausibility_score(fire, wind, target, request.target_time_hours)
        assert breakdown["concentration_raw"] == pytest.approx(expected, rel=1e-12, abs=0)

    if "exception" in fixture:
        # The archived exception documents the baseline. Empty data now succeeds.
        result = attribution.attribute(request)
        assert result["candidates"] == result["geojson"]["features"] == []
    else:
        assert attribution.attribute(request) == fixture["output"]
