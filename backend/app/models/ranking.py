"""Shared, stable batch ranking using the original 50/30/20 calculation."""

import math

from .plume import bearing_deg, plausibility_score

MODEL_VERSION = "gaussian-legacy-1"


def rank_fires(fires, wind, target, target_time_hours):
    candidates = []
    for fire in fires:
        _, breakdown = plausibility_score(fire, wind, target, target_time_hours)
        bearing = bearing_deg(fire["lat"], fire["lon"], target["lat"], target["lon"])
        angle = abs((bearing - wind["dir_deg"] + 180) % 360 - 180)
        candidates.append({
            "fire_id": fire["id"],
            "lat": fire["lat"],
            "lon": fire["lon"],
            "frp": fire["frp"],
            "detection_confidence": fire["confidence"],
            "angle_deg": angle,
            **breakdown,
        })
    if not candidates:
        return []

    logs = [math.log(candidate["concentration_raw"] + 1e-300) for candidate in candidates]
    lo, hi = min(logs), max(logs)
    span = hi - lo
    for candidate, log_value in zip(candidates, logs, strict=True):
        plume = (log_value - lo) / span if span > 0 else 1.0
        alignment = candidate["wind_alignment_score"]
        timing = candidate["time_score"]
        candidate["confidence"] = round(min(1.0, 0.5 * plume + 0.3 * alignment + 0.2 * timing), 3)
        candidate["concentration_relative"] = round(plume, 3)
        candidate["concentration_normalized"] = plume
        candidate["points"] = {"plume": 50 * plume, "alignment": 30 * alignment, "timing": 20 * timing}
    return sorted(candidates, key=lambda candidate: candidate["confidence"], reverse=True)
