# SmokeTrace

**Physics-informed ranking of potential smoke sources for a Delhi receptor.**

**Team Codevaders**

AI First Hackathon, Summer School '26 — Track: AI for Bharat: Governance & Social Impact

---

## The Problem

Every winter, large-scale crop residue burning across Punjab and Haryana sends smoke into Delhi-NCR, making it one of the most polluted regions on Earth for weeks at a time. Existing tools like SAFAR or Bhuvan only tell you "a fire occurred here." No system tells you which specific field is responsible for a given pollution spike, so enforcement stays reactive and symbolic instead of targeted.

---

## What SmokeTrace Does

SmokeTrace ranks detections by how plausibly smoke could reach Delhi under a simplified wind and dispersion model. Scores are relative to the batch.

---

## AI / Model Architecture

The core of SmokeTrace is a **physics-informed Gaussian plume dispersion model**, not a machine-learned classifier. This was a deliberate choice: it's explainable, verifiable, and doesn't require a labeled training set that doesn't exist for this problem.

### Pipeline

1. **Load** the six bundled synthetic detections for local Replay. The V2 adapters separately read recent or standard archive VIIRS detections.

2. **Select** the fixed synthetic wind or interpolate wind (10 m u/v components) from bundled ERA5 for the target time and location.

3. For each candidate fire, **run a forward Gaussian plume simulation** using standard Pasquill-Gifford dispersion coefficients, treating the fire's FRP (Fire Radiative Power) as a proxy for emission rate.

4. **Score** each candidate on three components:

   - **Wind alignment** – does the wind blow from the source toward the target spike?
   - **Concentration** – how strong would this fire's plume be at the target's distance and crosswind offset?
   - **Time consistency** – does the travel time implied by wind speed and distance match the actual gap between fire detection and the observed spike?

5. **Rank** candidates by relative plausibility and return the top matches with supporting data (distance, wind alignment score, concentration, expected vs. actual time gap).

> Local Replay mode is explicit. The API returns `replay_synthetic` for fully synthetic inputs or `replay_synthetic_fires_era5_wind` for synthetic fires with historical ERA5 wind.

This means every score SmokeTrace produces can be explained in plain terms:

> "This fire is 290 km away, the wind was blowing directly toward Delhi at the right time, and the plume's simulated concentration at Delhi's location was high."

---

## Tech Stack

| Layer | Technology |
|-------|------------|
| Backend | FastAPI (Python) — stateless, no database |
| Dispersion model | Pure-Python Gaussian plume implementation (Pasquill-Gifford) |
| Frontend | Static HTML/CSS/JS, Leaflet (via CDN, no build step) |
| Fire data | Bundled synthetic detections for Replay, NASA FIRMS VIIRS via the V2 adapters |
| Wind data | Bundled ERA5 or synthetic wind for Replay, Open-Meteo 10 m modelled wind via the V2 adapter |
| Geospatial | Haversine distance, bearing calculations (no PostGIS dependency) |

> **Why no database/Docker/PostGIS?**

For a 48-hour build, doing the geospatial math directly in Python against live/bundled data gets full attribution logic working with zero infrastructure setup, letting the team focus entirely on the model and UI instead of environment configuration.

---

## Local Setup

No Docker, no PostGIS, no Node build step.

### Backend

```bash
cd backend
python -m venv venv

# Windows
venv\Scripts\activate

# macOS/Linux
source venv/bin/activate

pip install -r requirements.txt
```

Local Replay works without credentials. Revoke and replace the FIRMS key exposed in the original Git history before making a FIRMS request. Pass the replacement via `FIRMS_MAP_KEY` in the environment or a future GitHub Actions secret. The adapters do not load `.env` files automatically.

Run the backend:

```bash
uvicorn app.main:app --reload --port 8000
```

Backend runs at:

```
http://localhost:8000
```

Verify with:

```bash
curl http://localhost:8000/health
curl http://localhost:8000/api/demo-case
curl "http://localhost:8000/api/demo-case?wind_source=era5"
```

---

### Frontend

No build step — it's static HTML/CSS/JS.

```bash
cd frontend

python -m http.server 5173 --bind 127.0.0.1
```

Open:

```
http://localhost:5173
```

- `index.html` — Landing page
- `app.html` — Map dashboard

---

### Running a Local Replay

```bash
curl -X POST http://localhost:8000/api/attribute \
  -H "Content-Type: application/json" \
  -d '{
        "target_lat":28.6139,
        "target_lon":77.2090,
        "target_time_hours":81
      }'
```

`target_time_hours` is hours elapsed since the reference timestamp `2024-11-01T00:00:00Z` (matches the bundled ERA5 file's date range).

### Verifying the V2 adapters

From the repository root:

```sh
python -m pip install -r backend/requirements.txt -r requirements-dev.txt
python -m pytest -q -m "not live"
python -m ruff check backend tests
```

After the owner confirms key rotation, make the new key available as `FIRMS_MAP_KEY` in the process environment and set `SMOKETRACE_LIVE_OPT_IN=1`. Run `python -m pytest -q -s -m live tests/test_live_opt_in.py`. Check that the test ran. The adapters are standalone. The local API uses offline Replay.

---

## V2 static site

Start a static server from the repository root with `python -m http.server 5173 --bind 127.0.0.1`. Open [the V2 site](http://127.0.0.1:5173/site/) or [the bundled Replay](http://127.0.0.1:5173/site/#replay). Replay works without FastAPI or a FIRMS key. Live needs a valid `site/data/latest.json` from the snapshot builder.

To verify the browser flows, install `requirements-browser.txt`, run `python -m playwright install chromium`, then run `python -m pytest -q tests/browser tests/test_replay.py`.

The [Pages release runbook](docs/PAGES_RELEASE.md) covers the clean-history export, staging tests, publication settings and recovery.

## Snapshot builder

Run from the repository root. These examples work offline:

```sh
python -m scripts.build_snapshot --mode live --fixture tests/fixtures/live_ok --at 2024-11-04T09:00:00Z --output .tmp/stage2/latest.json
python -m scripts.build_snapshot --validate .tmp/stage2/latest.json
python -m scripts.build_snapshot --mode replay --wind-source era5 --output .tmp/stage2/replay.json
```

For approved real ingestion, `python -m scripts.build_snapshot --mode live` uses the current UTC hour and the environment key. Its default output is `site/data/latest.json`. The builder validates the complete file before atomically replacing the previous snapshot. Fixture output stays outside the site tree.

For a recoverable run, add `--run-id RUN_ID --output FRESH_DIRECTORY/latest.json --previous PRIOR_DIRECTORY`. Use `--bootstrap` in place of `--previous` only when establishing the first verified publication. The previous directory is read-only and contains `health.json` and any last successful `latest.json`. Exit 0 indicates a fresh snapshot. Exit 3 indicates a handled failure with a staged health file and any last good snapshot preserved byte for byte. Exit 1 means the caller must discard the staged directory. The public deployment workflow is separate.

## Historical evaluation

The [evaluation protocol](evaluation/PROTOCOL.md) records the proposed ground-station study and remaining coverage checks. Run the deterministic synthetic fixture with `python -m scripts.backtest --manifest evaluation/episodes.json --verify-inputs --output .tmp/eval-a`. Its daily table and correlations exercise the software.

## Key Endpoints

| Endpoint | Purpose |
|----------|---------|
| `GET /health` | Backend liveness check |
| `POST /api/attribute` | Run the plume model for a given target latitude, longitude, and time, then return ranked candidate sources |
| `GET /api/demo-case` | Bundled Delhi / Nov-2024 Replay with optional `wind_source=era5` |

---


## Feasibility and Known Limitations

- All data sources (FIRMS, ERA5) are public and free, making this a near-term deployable tool rather than a speculative concept.

- ERA5's ~0.25° grid resolution captures regional wind direction reliably but cannot pinpoint individual fields with high precision.

- Overlapping fires can produce similar patterns. The score compares candidates within one batch.

- No crop-mask filtering yet, so some detected hotspots may not be agricultural burns specifically.

---

## Team

| Member | Role |
|--------|------|
| **Debdut Pal** | Lead, Data & Modeling |
| **Parth Mehrotra** | Backend & API Integration |
| **Sayan Biswas** | Frontend & UI |
