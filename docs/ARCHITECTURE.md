# SmokeTrace Live V2 architecture

> This document describes version 1. For the current model and page, see [SPEC_V2.md](SPEC_V2.md).

## 1. Verified baseline

The dedicated workspace started empty. The named upstream was cloned here and a local V2 branch created at the upstream main tip. The exact commit and offline observations are in PROGRESS.md. The clone contains 19 tracked files. There is no tracked test suite, workflow, license file, PM2.5 series, historical fire CSV or static snapshot. The README credits Team Codevaders. Retain Debdut Pal (Data & Modeling lead), Parth Mehrotra (Backend & API Integration) and Sayan Biswas (Frontend & UI). Confirm redistribution rights with owners before public V2 release.

| Owning source | Observed behavior and consequence |
|---|---|
| backend/app/main.py and backend/requirements.txt | FastAPI mounts the router under /api. /health always returns ok. CORS allows every origin, method and header. Six unpinned dependencies include requests, xarray, netCDF4 and NumPy. The static site needs none of the server machinery. |
| config.py and services/firms_client.py under backend/app | Environment lookup has a tracked literal credential fallback. The key travels in the URL. Default request is VIIRS_SNPP_SP for five days beginning 2024-11-01 over 74,27,78,31. Sequential IDs depend on input order. Missing FRP becomes 10 MW, unknown confidence defaults to 50, malformed rows disappear, empty results raise. |
| services/era5_client.py and data/era5_wind.nc | Lazily opens a 62,643-byte subset. Grid is 17 × 17 from 31–27°N, 74–78°E, with 20 times from Nov 1 00Z to Nov 5 18Z, 2024. Interpolates u10/v10 in space/time, then uses hypot and atan2(east,north) for a TOWARDS bearing. Out-of-domain interpolation can yield NaN. Preserve this offline route. |
| routers/attribution.py and data/demo_case.py | GET /api/demo-case calls POST handler logic with a fixed Delhi target. It still requests FIRMS. A successful archive fetch plus ERA5 is labelled live. Any exception prints a traceback and substitutes six synthetic fires **and synthetic wind**. API labels fallback, but the browser gives no corresponding mode distinction. A failed HTTP exception can include the credential-bearing URL. |
| models/plume.py → routers/attribution.py | Pure math produces raw concentration, distance, alignment and timing. Router discards the first composite score and calculates the published one over the entire batch. Sends top 15 candidates plus all points in GeoJSON. Empty input reaches min/max on an empty sequence. Equal raw concentrations, including all zeros, get full plume credit. |
| frontend/index.html, app.html and style.css | Landing page claims terrain and specific causes. App fetches localhost:8000, uses Leaflet 1.9.4, CARTO tiles and unpinned Lucide. HTML string interpolation needs safe DOM replacements for external values. Average score divides by candidate length. Keep the map/list interaction and palette. Replace percent-confidence and causal copy. |

### Model and parity boundary

For a fire with FRP proxy Q, target separation d in km and wrapped bearing difference θ, the code uses x = d cos θ and y = 1000 d sin θ. For positive x, σy = 1000 a xᵇ and σz = 1000 c xᵈ (the exponent here is the coefficient table’s d). The centerline prefactor is Q/(2πuσyσz), multiplied by exp(−y²/(2σy²)) and the sum of the direct and reflected vertical Gaussians at z ± H. Default stability D, H = 50 m, z = 0 m. Nonpositive wind, distance below 0.01 km or nonpositive x returns zero. An unused x_m and a comment claiming meter-valued sigmas conflict with the extra factor of 1000. Travel time itself uses km/(m/s × 3.6) correctly. Preserve executable behavior and require a documented coefficient source, dimensional example and paired outputs before any unit correction.

Alignment = max(0, cos θ). Timing = exp(−|elapsed − expected|/4 h) for nonnegative elapsed, else zero. Calm uses a 999 h sentinel for expected travel. The router uses the **two-decimal** alignment and timing factors. For each raw C take ln(C + 1e−300), min-max scale over all candidates and use 1 for zero span. Apply 0.5/0.3/0.2, cap at 1, round to three decimals, then stable-sort descending. The displayed relative concentration is rounded separately after scoring. Tied scores retain input order. Preserve summation order and legacy API shape in parity tests. Show “undefined in calm wind” in the UI while keeping legacy scoring. For uniform batches label the full 50-point contribution as a normalization artifact. A change to zero credit or alternative scaling is a separate scientific decision.

Single receptor wind, neutral steady-state dispersion and FRP as a relative emission proxy omit changing winds along the path, chemistry, deposition, terrain, plume rise variability and non-fire PM sources. Orbital sampling, cloud cover and repeated detections affect comparisons. A detection is neither a confirmed agricultural burn nor a distinct fire incident. No causal, surface-exposure or calibrated probability claim follows.

## 2. Batch design and source policy

```mermaid
flowchart LR
  F[NASA FIRMS VIIRS] --> I[Validate UTC rows and window]
  W[Open-Meteo receptor wind] --> I
  I --> R[Shared plume and full batch ranking]
  E[ERA5 and labelled replay inputs] --> R
  R --> S[Validate snapshot and record run outcome]
  S --> P[GitHub Pages artifact]
  P --> U[Static Leaflet application]
  R --> A[Optional local FastAPI]
```

One Python process per snapshot, two provider requests on the normal path, one static site. Proposed file ownership:

| Path | Responsibility |
|---|---|
| backend/app/services/{firms_client,openmeteo_client,era5_client}.py | Provider-specific parsing, units, time and sanitized outcomes. Keep archive access explicitly parameterized. |
| backend/app/models/{plume,ranking}.py | Preserve point physics and extract full-batch normalization, contributions and ordering. Pure inputs/outputs, no FastAPI, files, clock or network. |
| backend/app/snapshot.py | Assemble versioned public fields, validate finite values, counts and time invariants. Local API router adapts the same engine to legacy fields. |
| scripts/build_snapshot.py | Capture clock once, select mode, call adapters and engine, validate temporary output and atomically replace site/data/latest.json on success. |
| site/{index.html,app.js,style.css,vendor/,data/} | Relative URLs and hash navigation. Reuse Leaflet locally with its license and CSS assets. Commit small curated Replay inputs/outputs with manifests when redistribution permits. |
| scripts/backtest.py, evaluation/ | Versioned episode manifests, checksums, deterministic daily tables, results and limitations. Keep heavy data off Pages. |
| tests/, .github/workflows/{checks,pages}.yml | Offline fixtures and smoke tests, separate untrusted PR checks and trusted publication. |

Live adapters use the standard library HTTPS client. It avoids request-URL debug logs and redirect forwarding for FIRMS, whose credential is in the URL path. Import xarray, SciPy interpolation dependencies, netCDF4 and NumPy only on Replay paths that need them. Keep FastAPI/uvicorn in the local dependency set. Use pytest and Ruff, and add browser tooling for smoke tests. No database, training service or frontend build framework is needed.

**Proposed Live inputs for approval.** Fix target at 28.6139°N, 77.2090°E. Choose one product, VIIRS_NOAA20_NRT, to limit cross-platform duplicate sampling. Name it visibly. Use a regional rectangle (proposed W73.5 S27 E79 N33) including Punjab, Haryana and Delhi-NCR and adjacent territory. Describe it as a bounding box and draw its extent. If state-only results are required, approve a licensed boundary mask before evaluation. End at the most recent complete UTC hour T. Request a three-calendar-day recent FIRMS window and keep only (T−48 h,T]. Handle midnight explicitly using dated inclusive calendar requests when needed to cover that interval. Parse UTC YYYY-MM-DD + zero-padded HHMM and require finite in-range coordinates and nonnegative finite FRP. Preserve reported detection confidence separately, including unknown. Deduplicate exact repeats using product, satellite, sensor, time and original coordinates. Preserve order of first occurrence. Track conflicting duplicates as errors. Do not merge neighboring pixels.

Open-Meteo forecast hourly wind_speed_10m,wind_direction_10m at the target, timezone=GMT, wind_speed_unit=ms, past_days sufficient to cover T. Require exact T in the response, expected units, finite nonnegative speed and direction in [0,360]. Convert meteorological FROM exactly once with (from + 180) % 360. Keep original, conversion and returned grid coordinates in provenance. Calm is valid with a supplied direction. Missing direction blocks ranking under the legacy formula. The snapshot represents conditions at a chosen receptor hour, independent of whether any PM spike was measured.

Use finite connect/read timeouts, a total job deadline and at most two bounded retries for 429, network timeouts and 5xx, respecting Retry-After within the deadline. No retry for auth or schema errors. Validate header even on HTTP 200. Header-only valid CSV plus valid wind yields quiet. Blank body, provider error text, missing required columns, conflicting duplicate, missing wind or malformed rows cause failed Live publication under a conservative initial policy. Count invalid rows and reasons. Bounds/window exclusions count separately. Only classified success can yield zero detections. A quiet window describes returned observations, with satellite coverage unknown unless independently established.

## 3. Snapshot, health and publication

| Contract v1 | Required semantics |
|---|---|
| Identity | schema_version (integer major), model_version (algorithm/coefficients/rounding), code_sha, snapshot_id, mode (live/replay), dataset_kind and per-source provenance. Replay may mix synthetic detections and observed/modelled winds with explicit component labels. |
| Time and area | UTC ISO 8601 with Z for generated_at, target_at, window_start, window_end, retrieval times and wind valid_at. Include bbox [W,S,E,N], target lat/lon and proposed stale_after = target_at + 6 h. Browser computes age at view time. |
| Sources | Product/model selection, endpoint host/path template without keys, query variables, units, generations if available, source credit/license link, returned grid, rows received/invalid/duplicate/excluded/accepted, newest detection or null. No raw URLs from requests. |
| Output | state active/quiet, wind speed_ms, from_deg and towards_deg, candidates in stable full ranking order. Each has stable observation ID, lat/lon, acquired_at, frp_mw, detection confidence, raw relative transport, normalized plume, rounded alignment/time factors, angular difference, distance_km, travel_hours, elapsed_hours, points for each factor and total on 0–100 scale. |
| Invariants | Score from full precision normalized plume and legacy rounded factors. Publish total = 100 × legacy rounded final score. Expose component points before presentation rounding and explain possible rounding drift. Validate ranges, unique IDs, chronological bounds, order, count reconciliation, source/mode consistency, UTC, finite JSON and empty-state consistency. Reject unsupported schema. Map all candidates, initially list first 15 with more available. |

health.json holds schema version, latest attempt/run ID, observed source outcomes (ok, empty, unavailable, invalid, unattempted), sanitized failure code, counters, duration, last successful build time and snapshot_id, plus at most 56 recent attempts. Record UTC start and finish. A failed build retains the prior payload and timestamps, while its own status advances. Publish the run link for deployment outcome, which becomes known after artifact upload. A disabled scheduler or failed deploy cannot report itself on Pages. Display last reported attempt and compute staleness locally. First-ever failure shows “No valid Live snapshot yet” with health and Replay.

**Deployment and recovery.** After explicit approval use a separate public V2 repository with sanitized current source and team attribution. Keep the original and local baseline history intact. Do not mirror the inherited secret into the new remote. Schedule on the V2 default branch at UTC cron `17 */3 * * *`, also workflow_dispatch. Protect publication to the trusted default ref. Single workflow-wide concurrency group, cancel-in-progress false, serialize manual and scheduled runs. Use standard Ubuntu, SHA-pinned official actions, small timeout, contents:read. Expose the secret only to the fetch step. PR checks use offline fixtures with no secrets or publish permission.

Use the currently deployed Pages files as the durable last-good copy. Before building, retrieve latest.json and health.json from the canonical Pages base with cache revalidation, verify schema/IDs and enforce monotonic target time. A transient read error must abort deployment. Allow explicit first-launch bootstrap only after verifying there has been no prior deployment. A validated previous health record with no success permits latest.json to be absent. Freeze previous bytes. Build into a separate directory. On handled ingestion failure, package previous latest.json byte-for-byte with updated health and flag the workflow failed **after** the recovery deployment. If state continuity, validation, packaging or deploy fails, keep the existing site. On repeated run ID, upsert its health record. Refuse an older candidate even after a retry. Test recovery across two fresh runner directories.

Set Pages source to GitHub Actions. Build only allowlisted site files, scan final artifact, configure-pages → upload-pages-artifact → deploy-pages in a dependent job with pages:write, id-token:write and github-pages environment. Short artifact retention (one day) for transfer. Keep only current Live data and bounded health on site. Curated Replay/evaluation inputs use versioned manifests. No accumulating generated commits or reliance on cache/artifact survival. Roll back site code with a reviewed revert and rebuild against validated deployed data. For incompatible schema restore a previously verified compatible site+snapshot pair from a curated release backup before migration. Preserve an operator backup before any schema-changing rollout.

## 4. Public workspace

```text
Live   Replay   Research   About                    System health
Delhi target hour UTC  |  detection window  |  source status and age
┌──────────────────────────────────────┬──────────────────────┐
│ Map (~70%)   extent, Delhi, detections│ Ranked detections    │
│ wind TOWARDS, selected marker         │ Why this fire?       │
│ legend, scale and tile attribution   │ plume       __ / 50  │
│                                      │ alignment   __ / 30  │
│                                      │ timing      __ / 20  │
└──────────────────────────────────────┴──────────────────────┘
Relative plausibility, distance, bearing difference, travel time and provenance
```

Reuse #0D1013, #151A1E, #1B2126, #2A3238, #FF6B35 and #5B8DEF. Keep numeric labels legible and motion restrained. Text and icons distinguish selected/stale/error states. List and map select the same observation. Keyboard-accessible list provides the full map alternative. At phone widths stack summary, bounded map, list, then expanded details. Provide skip-to-list, visible focus, labelled map controls, polite status announcements, reduced motion and contrast checks. Show combined points out of 100 with the three contributions, angle and time gap. Explain each deterministically from the stored result.

Quiet view retains target, coverage extent, valid receptor wind, source windows, latest check and Replay link. Stale view retains last valid ranking with its date and failure status. Replay is pinned to a case manifest. Research shows daily comparisons, coverage, sensitivity when available and limitations. About carries architecture, sources, developer links and credits. System Health is a disclosure panel. If tiles fail, keep the map overlays and list usable. Any later plume footprint must sample the same concentration function on a documented grid with labeled relative contour levels and parity checks. Omit shapes until then.

## 5. Evaluation protocol for approval

Use scripts/backtest.py with manifests for two or three predetermined multi-day periods (propose Nov 1–14 2024, Nov 1–14 2025 and a contrasting July 1–14 2025). Dates are proposals, not verified coverage. Freeze windows, product, region, station, units and QC thresholds before examining correlations. Get one consistent historical VIIRS standard product, historical hourly receptor wind (fixed reanalysis product), and Delhi PM2.5. Archive immutable inputs where permitted, with source identifiers, download dates, units, UTC offsets, checksums, code SHA, environment lock and license. Do not silently combine NRT and archive products. Publish exclusion counts and any differences from Live. The bundled ERA5 subset cannot cover these episodes.

For each unique observation i, evaluate existing raw receptor Cᵢ using wind at its acquisition hour (floor UTC) and the fixed target. Assign its contribution once to estimated arrival time tᵢ + distance_km/(3.6 × speed_ms). Calm contributes zero with no arrival estimate. Aggregate ΣCᵢ per UTC arrival day as a relative transport index. This is a sampling-dependent proxy, with no assumed emission duration or conversion to PM mass. Pre-register a 48 h maximum transit horizon to match Live history, count later arrivals separately, ingest a 48 h warm-up before each episode, and censor days without complete source coverage. Missing wind is missing information. Exclude affected arrival days conservatively across the horizon. Keep this evaluation operator versioned separately from the ranking.

On day D compare the arrival-index and two simpler predictors (acquisition-day distinct detection count and sum of reported FRP in MW over the same region) to D’s mean Delhi PM2.5 in µg/m³. Primary endpoint is one preselected, documented Delhi ground station with quality flags, verified reuse and coordinates. Translate local IST timestamps to UTC before aggregation. Require at least 18 distinct valid hourly values per day. If only Open-Meteo/CAMS is usable, publish a separate model-to-model comparison with explicit label and no station-validation claim. Never fill missing days with zero. A verified available fire product returning no detections is a valid zero, subject to sampling limitations.

Compute Pearson r and Spearman ρ with average ranks for ties using identical complete days across predictors. Report candidate days, matched n, exclusions by source, per-episode results and pooled descriptive results with episode labels. Mark constant inputs or n < 3 undefined and small samples exploratory. Predeclare same-day primary, optional one-day lag as sensitivity, never choose the best lag after inspection. Show daily series/scatter and raw tables even when correlations are weak or negative. Serial dependence, weather, local emissions and season selection limit interpretation. Publish coverage failure if data are insufficient. No operational or résumé claim without a dated reproducible result.

## 6. Official constraints checked on 2026-12-11

- FIRMS Area accepts day ranges 1–5. A key allows 5,000 transactions per 10 minutes, and requests can consume multiple transactions. Check product/date availability for backfills. Credit NASA LANCE FIRMS and the specific VIIRS product. Record product citation and redistribution terms before publishing archived inputs. [NASA Area API](https://firms.modaps.eosdis.nasa.gov/api/area/)
- Open-Meteo free access is for noncommercial use, with limits of 600/min, 5,000/hour, 10,000/day and listed monthly 300,000. Credit Open-Meteo, link CC BY 4.0 and identify transformations. Confirm the public portfolio qualifies, especially if used commercially or for promotion. Recheck the underlying model credits. CAMS output is modelled air quality. [Terms](https://open-meteo.com/en/terms) · [Quotas](https://open-meteo.com/en/pricing) · [Wind variables](https://open-meteo.com/en/docs) · [AQ model and attribution](https://open-meteo.com/en/docs/air-quality-api)
- The ERA5 single-level catalogue lists CC BY and DOI 10.24381/cds.adbb2d47. Match the bundled file to the source and include the applicable Copernicus credit and modification notice before public Replay. [CDS catalogue](https://cds.climate.copernicus.eu/datasets/reanalysis-era5-single-levels?tab=overview)
- Use standard OSM raster tiles for ordinary interactive viewing. Use its HTTPS endpoint, visible linked © OpenStreetMap contributors attribution, browser referrer and normal caching. No prefetch, bulk download or offline tile pack. Service is best effort. [OSMF tile policy](https://operations.osmfoundation.org/policies/tiles/)
- Free Pages supports public repos, up to 1 GB published and a soft 100 GB/month bandwidth cap. Deploy timeout is 10 minutes. Standard public runners are free. Artifact storage has separate allowances. Disable paid overage, bound artifact sizes and record actual billing. Scheduled runs can be delayed or dropped, require the default branch and may disable after 60 days of public-repo inactivity. [Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits) · [Custom deployment](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages) · [Schedule behavior](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) · [Billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions)
