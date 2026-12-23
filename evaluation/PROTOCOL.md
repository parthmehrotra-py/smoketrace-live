# SmokeTrace historical evaluation

## Approved study design

The owner approved the arrival-day operator, the ITO CPCB station and November 1–14, 2024, November 1–14, 2025 and July 1–14, 2025 (inclusive UTC). Each fire and wind input window includes 48 hours of warm-up. The operator and dates were fixed before inspecting correlations. See [the results](RESULTS.md) for realized coverage and input provenance.

| Input | Candidate source at preregistration |
|---|---|
| Fire observations | NASA LANCE FIRMS VIIRS NOAA-20 Standard Processing, using the Live bounding box. NASA lists the product. The keyed availability endpoint and requested date/region files have yet to be checked. A successful query with verified coverage and an empty file header is a zero-detection day. [FIRMS availability](https://firms.modaps.eosdis.nasa.gov/api/data_availability) |
| Receptor wind | Copernicus/ECMWF ERA5 hourly 10 m u/v winds at the existing receptor, using the bundled Replay's interpolation method. The catalogue covers all three proposed windows at product level. The repository subset covers only November 1–5, 2024. Retrieve and verify the actual coverage and credit the derived winds. [ERA5 CDS catalogue](https://cds.climate.copernicus.eu/datasets/reanalysis-era5-single-levels?tab=overview) |
| Ground-station PM2.5 | ITO, New Delhi, CPCB, OpenAQ location 5613. It reports measured PM2.5 in µg/m³ and has reporting history since 2018. A CPCB-derived OpenCity resource is labelled 2024–25. The OpenCity datastore metadata request returned HTTP 403. Select one PM2.5 sensor and verify coordinates, the applicable reuse terms, timestamps, QC/sampling and per-day coverage before freezing inputs. Per-window usable hours are pending. [OpenAQ station](https://explore.openaq.org/locations/5613) · [OpenCity ITO archive](https://data.opencity.in/dataset/delhi-hourly-air-quality-reports/resource/890f786d-fb9f-475e-8516-191bfa1b01ea) |

## Frozen input contract

Keep each empirical submission separate from the fixture manifest. Set `kind` to `ground_station` or `modelled_air_quality` throughout the manifest and each PM source. Use `approved: true` only once the owner approves the dates, operator and PM source. Use one stable `series_id` for the same PM sensor and one `product` per fire and wind source across episodes. Include source product and version, station or grid coordinates, query settings, retrieval time, credits/terms, QC rules, extraction tool revision and hashes of upstream and normalized files. Do not publish source files unless their terms permit it.

| File | Normalized columns |
|---|---|
| Fire CSV | `id,time,lat,lon,frp_mw`. Deduplicate by stable source observation ID before freezing. The source manifest's `covered_utc_days` records confirmed query coverage independently of returned counts. |
| Wind CSV | `time,speed_ms,from_deg`. One sample per UTC hour at the receptor. Record how the ERA5 vector became a bearing. |
| PM CSV | `time,pm25_ug_m3,quality`. One UTC-aligned hourly sample per selected sensor after conversion and QC. Use explicit UTC or offset timestamps. Represent flags as `valid`, `invalid` or `missing`. Preserve absent or invalid values as missing. |

The operator and correlation protocol are in Architecture §5. The primary comparison uses the same complete UTC arrival day for all predictors and the daily observed mean. This first version implements the preregistered same-day comparison only. The transport proxy adds unnormalized raw values once per arrival within 48 hours. Calm wind contributes zero. Missing source coverage invalidates affected arrival days. Report Pearson and Spearman with matched n and exclusions. A modelled PM2.5 run is a separate model-to-model evaluation.

## Reproduce the software fixture

```sh
python -m scripts.backtest --manifest evaluation/episodes.json --verify-inputs --output .tmp/eval-a
python -m scripts.backtest --manifest evaluation/episodes.json --verify-inputs --output .tmp/eval-b
git diff --no-index --exit-code .tmp/eval-a .tmp/eval-b
```

The fixture covers midnight arrival, warm-up, calm wind, long transit, a verified zero-count day and an incomplete day. It exercises the calculation without making an empirical performance claim. The output directory contains machine-readable daily series and per-episode and pooled statistics.
