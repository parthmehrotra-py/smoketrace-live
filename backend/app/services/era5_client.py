"""Wind lookup from the bundled real ERA5 netCDF file (Punjab/Haryana, Nov 2024).
Pre-downloaded so the demo never depends on a live, queued CDS API call.
"""
import math
from datetime import datetime
from pathlib import Path

import numpy as np
import xarray as xr

from ..config import REFERENCE_ISO

_NC_PATH = Path(__file__).parent.parent / "data" / "era5_wind.nc"
REFERENCE_TIME = datetime.fromisoformat(REFERENCE_ISO.replace("Z", "+00:00")).replace(tzinfo=None)

_ds = None


def _dataset():
    global _ds
    if _ds is None:
        _ds = xr.open_dataset(_NC_PATH)
    return _ds


def wind_at(lat, lon, hours_since_ref):
    """Interpolated wind speed (m/s) and bearing (deg, direction wind blows TOWARDS) at a point/time."""
    ds = _dataset()
    t = np.datetime64(REFERENCE_TIME) + np.timedelta64(int(hours_since_ref * 3600), "s")
    point = ds.interp(latitude=lat, longitude=lon, valid_time=t, method="linear")
    u, v = float(point["u10"].values), float(point["v10"].values)
    speed = math.hypot(u, v)
    dir_deg = (math.degrees(math.atan2(u, v)) + 360) % 360  # bearing wind blows towards
    return {"speed_ms": round(speed, 2), "dir_deg": round(dir_deg, 1)}
