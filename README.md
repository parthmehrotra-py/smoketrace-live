# SmokeTrace

Where did Delhi's air come from, and which detected fires could it have passed on the way?

Site: <https://smoketrace-live-site.vercel.app>

Version 2 is designed and built by Parth Mehrotra. Version 1 was a three-person hackathon project by Team Codevaders, described [at the end](#version-1-hackathon).

## What version 2 does

It traces the air arriving in Delhi back 48 hours and compares those paths with satellite fire detections. It then lists the districts whose fires the weather models agree the air passed. It does not show that any fire caused the pollution measured in Delhi, and it does not estimate pollution levels.

The page in `site/` shows:

- **Season:** built days from October and November 2026, with a map, a 48-hour slider and the fire areas.
- **Latest:** the same view for a current file. `.github/workflows/latest.yml` rebuilds it about every 3 hours once the repository variable `SMOKETRACE_LATEST` is `true` and the secret `FIRMS_MAP_KEY` is set. A failed run keeps the last good file, and the page shows its age.
- **How it works:** method, the PM2.5 check, limits, sources and credits.

## How the 54 paths work

- Three weather models, two heights, three changes of direction (30 degrees left, none, 30 degrees right) and three speeds (0.7, 1 and 1.3 times) give 54 paths.
- Each path steps back from Delhi in 15 minute steps. It stops early if it leaves the wind grid.
- Each fire is compared with where the air was at the time of the detection, allowing 3 hours either side.
- A path passes a fire when it comes within 20 km, or within 20% of the distance travelled if that is more.
- A detection is "supported" when paths from at least two weather models pass it.
- Influence is a relative score used to order fires and areas. It uses fire radiative power, distance from the paths and mixing height. It is not an amount of smoke.

The full description is in [docs/SPEC_V2.md](docs/SPEC_V2.md).

## Check against measured PM2.5

Daily total influence was compared with the median PM2.5 of Delhi stations for 3 October to 30 November, under [rules fixed in advance](evaluation/PROTOCOL_V2.md). Spearman rank correlation with 95% intervals:

| Number | 2025, 53 days | 2026, 46 days |
|---|---|---|
| This model | 0.51 [0.04, 0.67] | 0.56 [0.03, 0.78] |
| Total fire power | 0.40 [-0.20, 0.81] | 0.63 [0.01, 0.86] |
| Previous day's PM2.5 | 0.84 [0.50, 0.93] | 0.81 [0.46, 0.89] |

- The model and PM2.5 rose and fell together in both seasons, but the lower ends of both intervals are close to zero.
- It was not shown to do better than total fire power.
- It was not shown to add information beyond weather and the previous day's PM2.5 in both seasons. It did in 2026 only.
- The previous day's PM2.5 predicts much better than this model.
- A correlation does not show that smoke caused a reading.

39 stations were listed; 38 had enough data in 2025 and 32 in 2026. Full results are in [evaluation/RESULTS_V2.md](evaluation/RESULTS_V2.md).

## Run it locally

Python 3.13 is used by the workflows. Run all commands from the repository root.

```sh
python -m http.server 5173 --bind 127.0.0.1 --directory site
```

Open <http://127.0.0.1:5173/>. The page reads the files in `site/data/v2/`. It needs no key and no backend. The background map tiles and terrain load from the internet.

## Run the tests

```sh
python -m pip install -r backend/requirements.txt -r requirements-dev.txt -r requirements-browser.txt
python -m playwright install chromium
python -m pytest -q -m "not live"
python -m ruff check backend scripts tests
```

The one test marked `live` contacts external providers and is left out above.

## Build days

`scripts/build_v2.py` writes to `site/data/v2/` unless `--output` is given. It records the current Git commit in each file, so it needs a Git checkout.

```sh
python -m scripts.build_v2 day 2026-11-16
python -m scripts.build_v2 range 2026-10-01 2026-11-30
python -m scripts.build_v2 latest
python -m scripts.build_v2 validate site/data/v2/2026-11-16.json
```

- `day` always rebuilds that day. `range` keeps files that are still valid, unless `--force` is given.
- `--hour` sets the target hour in UTC (default 9).
- `day`, `range` and `latest` fetch fires from NASA FIRMS and wind from Open-Meteo. They need a FIRMS map key in the `FIRMS_MAP_KEY` environment variable. It is read from the environment only; `.env` files are not loaded. Do not put it in code.

This example uses recorded test inputs, with no key and no network:

```sh
python -m scripts.build_v2 day 2024-11-13 --fixture tests/fixtures/snapshot_v2 --wind tests/fixtures/wind_grid --output .tmp/v2-example
```

To repeat the PM2.5 check, see "Reproduce" in [RESULTS_V2.md](evaluation/RESULTS_V2.md#reproduce).

## Data sources and credits

- Fire detections: [NASA LANCE FIRMS](https://firms.modaps.eosdis.nasa.gov/), VIIRS NOAA-20.
- Weather data by [Open-Meteo.com](https://open-meteo.com/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- Contains modified Copernicus Climate Change Service information ([ERA5](https://doi.org/10.24381/cds.adbb2d47)).
- District boundaries from [geoBoundaries](https://www.geoboundaries.org/). See [sources and licences](backend/app/data/DISTRICTS.md).
- Map data from [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), with [OpenMapTiles](https://openmaptiles.org/) served by [OpenFreeMap](https://openfreemap.org/).
- [Terrain Tiles](https://github.com/tilezen/joerd/blob/master/docs/attribution.md) from the AWS open data registry.
- [MapLibre GL JS](site/vendor/maplibre/LICENSE.txt) and the [Anek Latin font](site/vendor/anek/LICENSE.txt), under their own licences.
- PM2.5: the [OpenAQ public archive](https://docs.openaq.org/aws/about), from stations run by the Central Pollution Control Board (CPCB), the Delhi Pollution Control Committee (DPCC), the India Meteorological Department (IMD) and the Indian Institute of Tropical Meteorology (IITM). Reuse terms are set by each provider, so station readings and daily values are not published.

## Limits

- Fires are searched only between 73.5-79°E and 27-33°N, while air paths can run further. Fires outside that area are missed.
- A path stops where it leaves the wind grid (72-80°E, 26-34°N), so some paths are shorter than 48 hours.
- Satellites see fires only at the moments they pass over, and cloud hides fires.
- Path error is about 40 to 75 km at 250 km from Delhi, so a single field cannot be named.
- Fire radiative power stands in for emissions. It is not a measurement of them.
- Vertical motion, chemistry, deposition, terrain and other pollution sources are left out.
- Repeated heat sources are removed by a screening rule. No site was individually confirmed.

## Licence

This repository has no LICENSE file, and no licence has been granted to reuse its code. Third-party data and libraries keep their own terms.

---

## Version 1 (hackathon)

AI First Hackathon, Summer School '26. Track: AI for Bharat, Governance & Social Impact.

Built by Team Codevaders:

| Member | Role in the hackathon build |
|---|---|
| **Debdut Pal** | Lead, Data & Modeling |
| **Parth Mehrotra** | Backend & API Integration |
| **Sayan Biswas** | Frontend & UI |

[Original repository](https://github.com/parthmehrotra-py/SMOKETRACE)

Crop residue burning in Punjab and Haryana can send smoke into Delhi in winter. Version 1 ranked fire detections by how plausibly their smoke could reach Delhi, using a Gaussian plume model (Pasquill-Gifford coefficients, fire radiative power standing in for emission rate) and one wind reading. Each detection got a relative plausibility score out of 100 from wind alignment, concentration and time consistency. It is not a machine-learned model. Its code and test fixtures are kept for comparison. Its exploratory PM2.5 check used one station: [evaluation/RESULTS.md](evaluation/RESULTS.md).

It has a local FastAPI backend and its own page in `frontend/`. To run its offline Replay, which uses six synthetic detections:

```sh
python -m pip install -r backend/requirements.txt
python -m uvicorn app.main:app --port 8000 --app-dir backend
```

In a second terminal:

```sh
python -m http.server 5173 --bind 127.0.0.1 --directory frontend
```

Open <http://127.0.0.1:5173/app.html>.
