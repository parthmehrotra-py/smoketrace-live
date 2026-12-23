import math

import pytest

from backend.app.models.plume import EARTH_R_KM
from backend.app.models.ranking import rank_fires


def test_gaussian_units_and_speed_at_known_distance():
    fire = {"id": "source", "lat": 0.0, "lon": 0.0, "frp": 10.0, "acq_time_hours": 0, "confidence": "n"}
    target = {"lat": 0.0, "lon": math.degrees(36 / EARTH_R_KM)}
    [row] = rank_fires([fire], {"speed_ms": 10, "dir_deg": 90}, target, 1)
    assert row["distance_km"] == 36
    assert row["expected_travel_hours"] == 1
    sigma_y_m, sigma_z_m = 80 * 36**0.894, 60 * 36**0.894
    expected = 10 * 2 * math.exp(-50**2 / (2 * sigma_z_m**2)) / (2 * math.pi * 10 * sigma_y_m * sigma_z_m)
    assert row["concentration_raw"] == pytest.approx(expected)
    assert row["points"] == {"plume": 50, "alignment": 30, "timing": 20}
    [upwind] = rank_fires([fire], {"speed_ms": 10, "dir_deg": 270}, target, 1)
    assert upwind["concentration_raw"] == upwind["wind_alignment_score"] == 0
    assert upwind["points"]["plume"] == 50  # Archived singleton behavior.
