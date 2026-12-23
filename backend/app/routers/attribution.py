import math
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from ..models.ranking import rank_fires
from ..data.demo_case import FIRE_EVENTS, WIND_FIELD, TARGET_SPIKE
from ..services import era5_client

router = APIRouter()


class AttributeRequest(BaseModel):
    target_lat: float = TARGET_SPIKE["lat"]
    target_lon: float = TARGET_SPIKE["lon"]
    target_time_hours: float = TARGET_SPIKE["time_hours"]


def _get_data(target_lat, target_lon, target_time_hours, wind_source):
    """Explicit, network-free Replay inputs."""
    if not all(math.isfinite(value) for value in (target_lat, target_lon, target_time_hours)):
        raise HTTPException(status_code=422, detail="Replay target values must be finite")
    if not -90 <= target_lat <= 90 or not -180 <= target_lon <= 180:
        raise HTTPException(status_code=422, detail="Replay target coordinates are out of range")
    if wind_source == "synthetic":
        return FIRE_EVENTS, WIND_FIELD, "replay_synthetic"
    # Validate the interpolation interval before converting the time to NumPy.
    if not 0 <= target_time_hours <= 114:
        raise HTTPException(status_code=422, detail="Target is outside bundled ERA5 coverage")
    wind = era5_client.wind_at(target_lat, target_lon, target_time_hours)
    if not all(math.isfinite(value) for value in wind.values()):
        raise HTTPException(status_code=422, detail="Target is outside bundled ERA5 coverage")
    return FIRE_EVENTS, wind, "replay_synthetic_fires_era5_wind"


@router.post("/attribute")
def attribute(req: AttributeRequest, wind_source: Literal["synthetic", "era5"] = "synthetic"):
    target = {"lat": req.target_lat, "lon": req.target_lon}
    fires, wind, source = _get_data(req.target_lat, req.target_lon, req.target_time_hours, wind_source)

    candidates = []
    for candidate in rank_fires(fires, wind, target, req.target_time_hours):
        candidates.append({
            key: value for key, value in candidate.items()
            if key not in {"concentration_raw", "concentration_normalized", "points", "angle_deg"}
        })

    features = [{
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [c["lon"], c["lat"]]},
        "properties": c,
    } for c in candidates]

    return {
        "target": {"lat": req.target_lat, "lon": req.target_lon, "time_hours": req.target_time_hours},
        "wind": wind,
        "data_source": source,
        "candidates": candidates[:15],
        "geojson": {"type": "FeatureCollection", "features": features},
    }


@router.get("/demo-case")
def demo_case(wind_source: Literal["synthetic", "era5"] = "synthetic"):
    return attribute(AttributeRequest(), wind_source)
