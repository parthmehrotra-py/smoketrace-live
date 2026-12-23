# Recorded Open-Meteo wind grids

Real responses, gzip-compressed (mtime 0), otherwise unmodified. Retrieved 2026-12-24.
Target 2024-11-13T09:00Z; whole days 2024-11-11 to 2024-11-13. Tests never regenerate these.

Credit: Open-Meteo, CC BY 4.0; contains modified Copernicus Climate Change Service information for ERA5

## Query

Built by `_request_path` in `backend/app/services/wind_grid.py`. `latitude` and `longitude`
are the 81 nodes of 26-34N, 72-80E at 1 degree, latitude-major (omitted below).

| File | SHA-256 | Source and remaining parameters |
|---|---|---|
| `era5.json.gz` | `25814c4f295f2826562bc80152136b1cba9421ccb6ddf60209953660db6294f3` | `https://archive-api.open-meteo.com/v1/archive` with `hourly=wind_speed_10m,wind_direction_10m,wind_speed_100m,wind_direction_100m,boundary_layer_height&models=era5&wind_speed_unit=ms&timezone=GMT&start_date=2024-11-11&end_date=2024-11-13` |
| `gfs.json.gz` | `fa472dc085efbc62a97967acecfd690d8e1b031cdb5f2430407862b6e146640a` | `https://historical-forecast-api.open-meteo.com/v1/forecast` with `hourly=wind_speed_10m,wind_direction_10m,wind_speed_100m,wind_direction_100m,boundary_layer_height&models=gfs_seamless&wind_speed_unit=ms&timezone=GMT&start_date=2024-11-11&end_date=2024-11-13` |
| `icon.json.gz` | `6780c06125f0cd099baf4c9fee4686d3fc6cb96a5e7723aa5656e067742e6ca7` | `https://historical-forecast-api.open-meteo.com/v1/forecast` with `hourly=wind_speed_10m,wind_direction_10m,wind_speed_100m,wind_direction_100m&models=icon_seamless&wind_speed_unit=ms&timezone=GMT&start_date=2024-11-11&end_date=2024-11-13` |
| `ecmwf.json.gz` | `4769f761074e83db3afd7f4ab1a95f9daa993d45736e83dbcf46f67675bdcfd6` | `https://historical-forecast-api.open-meteo.com/v1/forecast` with `hourly=wind_speed_10m,wind_direction_10m,wind_speed_100m,wind_direction_100m,boundary_layer_height&models=ecmwf_ifs&wind_speed_unit=ms&timezone=GMT&start_date=2024-11-11&end_date=2024-11-13` |
