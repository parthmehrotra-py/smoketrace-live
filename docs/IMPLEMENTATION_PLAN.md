# Implementation plan for Sol

Run commands from the V2 repository root. Stage 0 commands inspect existing material. Commands for Stages 1–5 are acceptance interfaces to implement in those stages. Use a clean virtual environment and install the pinned stage dependencies. Each stage inherits the tests of earlier stages. Record commands, actual outputs, file scope and owner decisions in PROGRESS.md. Stop at **every** gate. Deployment needs separate explicit authorization even after local verification.

## Stage 0 · Audit and architecture

- **S0-01** Establish isolated baseline and inspect dependencies, execution flow, NetCDF metadata, router, frontend and Git state. **S0-02** Probe baseline edge cases offline with provider substitution. **S0-03** Verify official service policies and produce the four planning files. Prerequisites are the named upstream and an isolated workspace. Evidence and remaining decisions are in PROGRESS.md.
- Verify with `git rev-parse --show-toplevel`, `git rev-parse HEAD`, `git branch --show-current`, `git status --short --untracked-files=all` and `git diff --exit-code HEAD -- backend frontend README.md`. Accept four new planning documents and the original tracked application tree. Rollback is confined to the planning branch. Stop for Stage 0 acceptance.

## Stage 1 · Security and live adapters

Prerequisite: Stage 0 accepted. Read Architecture §§1–2, 6. Owner may approve fixture/security work while deciding input policy. A real request requires a rotated key and provider eligibility.

1. **S1-01** Capture reviewed offline golden JSON against the baseline router with mocked acquisition, before editing application code. Include all six fixtures, top-15 truncation vs all features, identical positive, all-zero, singleton, tie order, angle wrap, future time and calm. Capture the empty exception as baseline evidence and specify the intended successful-empty V2 contract separately. Preserve raw/scaled values, scores and rounding with explicit tolerances for floating-point math. Store fixtures under tests/fixtures/, never regenerate as a side effect of tests.
2. **S1-02** Update backend/app/config.py, services/firms_client.py, routers/attribution.py, README.md and .gitignore. Remove literal fallback and obsolete key instructions, stop URL/body traceback logging. Strip secrets before logging or serialization. Keep legacy offline Replay explicit. Local /health reports process health. Restrict local CORS to documented origins. Record rotation confirmation without the value. Test failure paths with a unique fake sentinel supplied only at runtime.
3. **S1-03** Add services/openmeteo_client.py and separate FIRMS recent/archive modes. Implement approved window, bbox, product, UTC/unit validation, counters and bounded retries. Add requirements-dev.txt and pinned requirements for relevant paths. Use sanitized fixture responses, including empty headers, HTML/key errors, malformed CSV, 429, bad wind units, NaN, timezone rollover and mixed validity. Provide one opt-in real integration check that prints only status/counts, time and units.

```sh
python -m pip install -r backend/requirements.txt -r requirements-dev.txt
python -m pytest -q tests/test_legacy_ranking.py tests/test_adapters.py tests/test_security.py
python -m ruff check backend tests
python -m pytest -q -s -m live tests/test_live_opt_in.py
```

Run the last command only after the owner confirms rotation, with the replacement available as FIRMS_MAP_KEY and SMOKETRACE_LIVE_OPT_IN=1. Verify a real run executed instead of skipping. Accept offline parity, valid north-FROM → south-TOWARDS test, exact m/s, header-only differentiation, denied invalid payloads and absence of sentinel from exceptions/logs. If key or connectivity is missing, record the live check as blocked. Roll back adapter wiring independently, leaving the security fix in place. **Stop for Stage 1 review.**

## Stage 2 · Shared ranking and snapshot pipeline

Prerequisites: Stage 1 accepted, reviewed fixture set and approved input/edge policies. Read Architecture §§1–3.

1. **S2-01** Extract backend/app/models/ranking.py from the router. Preserve calculation, rounded factors, stable tie ordering, legacy top-15 response and full features. Keep raw transport for evaluation and precise components for explanations. Cover bearing wrap (359°/1°), upwind/downwind, calm, a hand-calculated metre/km example, and 36 km at 10 m/s = 1 h. Retain baseline equal-span rule unless a specific change is authorized.
2. **S2-02** Implement backend/app/snapshot.py and scripts/build_snapshot.py with strict v1 contract, explicit live/replay entry points, deterministic fixture clock, safe temporary writes, authorized empty handling and finite JSON. Validate before replacement. Deserialize and recheck the serialized blob. Support fixture-fed runs through the same public entry point. Document schema version independent of model version.
3. **S2-03** Wire optional FastAPI to shared logic. Keep input/output compatibility for successful legacy requests while labelling Replay honestly. Provide explicit synthetic and bundled ERA5 options and test without network. Reject out-of-domain historical queries. Snapshot path imports no web server or ERA5 stack in Live mode.

```sh
python -m pytest -q tests/test_legacy_ranking.py tests/test_engine.py tests/test_snapshot.py tests/test_local_api.py
python -m scripts.build_snapshot --mode live --fixture tests/fixtures/live_ok --at 2024-11-04T09:00:00Z --output .tmp/stage2/latest.json
python -m scripts.build_snapshot --validate .tmp/stage2/latest.json
python -m ruff check backend scripts tests
```

The offline live-adapter exercise uses a private test output directory. Block fixture-fed snapshots from the public Live path. Accept identical legacy scores/order, points reconciling within display rounding, legitimate empty success, and previously valid bytes surviving an invalid second build. Unknown unit references block coefficient changes only. Roll back the extraction to the secured Stage 1 version if parity fails. **Stop for Stage 2 review.**

## Stage 3 · Static frontend and Replay

Prerequisite: Stage 2 contract accepted. Read Architecture §§3–4, 6.

1. **S3-01** Build site/index.html, app.js, style.css and vendored Leaflet assets. Use relative URLs, hash routes and safe text rendering. Implement map/list/details, accessible health disclosure, all four navigation views and explicit active, quiet, stale, unavailable and invalid-schema states.
2. **S3-02** Generate a versioned Replay and manifest under site/data/replay/. Prefer a verified redistributable archive CSV with bundled ERA5. Otherwise ship the six synthetic detections with explicit synthetic label and ERA5 wind identified separately. Preserve the original fixed-wind case in regression fixtures. Show timestamps, credit, units, provenance and limitations for both modes.
3. **S3-03** Add browser tests using pytest-playwright/Chromium (dev only). Serve with a temporary nested project path. Stub network tile traffic and simulate outages. Verify focus, keyboard list/map selection, 375 px viewport, desktop layout, reduced motion, no external API requests from browser, no horizontal overflow and all contribution labels. Manually inspect readability, contrast and attribution.

```sh
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python -m pytest -q tests/browser tests/test_replay.py
python -m http.server 5173 --bind 127.0.0.1
```

Open /site/ on port 5173 for the manual check. Accept a working static site with FastAPI stopped, Replay usable on first-ever Live failure and all responsive states accessible without tiles. Missing archive rights block that case only. Roll back site version together with its schema-compatible assets. **Stop for Stage 3 review.**

## Stage 4 · Evaluation, reliability and observability

Prerequisites: Stage 3 accepted, preregistered methodology and permitted datasets for empirical claims. Read Architecture §§3, 5.

1. **S4-01** Implement scripts/backtest.py, evaluation/episodes.json, source manifests and deterministic output tables. Freeze data hashes and products before scoring. Build the acquisition count/FRP and arrival-day raw transport comparison with observed or separately labelled modelled PM2.5. Test warm-up, midnight arrivals, coverage, calm, ties, constants and timezone offsets against hand-worked cases.
2. **S4-02** Implement health assembly and recovery in backend/app/snapshot.py and scripts/build_snapshot.py. Record source-level results, run ID, timing, last success, counts and recent outcomes. Test success → timeout → quiet → recovery, bootstrap failure, invalid prior state, duplicate run, older candidate and failed deploy with separate clean workspaces. Never refresh old observation times.
3. **S4-03** Publish Research coverage, daily series, n and both correlations per baseline/episode, plus machine-readable output. For insufficient observations publish the precise coverage gap and an executable fixture evaluation. Mark the empirical acceptance item pending until rerunnable data exist. Expose health with snapshot identity.

```sh
python -m pip install -r requirements-eval.txt
python -m pytest -q tests/test_backtest.py tests/test_recovery.py tests/test_health.py
python -m scripts.backtest --manifest evaluation/episodes.json --verify-inputs --output .tmp/eval-a
python -m scripts.backtest --manifest evaluation/episodes.json --verify-inputs --output .tmp/eval-b
git diff --no-index --exit-code .tmp/eval-a .tmp/eval-b
```

Accept reproducible deterministic artifacts and honest results for 2–3 episodes, or an explicit owner-approved release with an empirical gap recorded. Keep volatile run timing outside reproducibility outputs. Separately log snapshot duration and row count per run. Roll back the research artifact or health renderer independently of the ranking. **Stop for Stage 4 review.**

## Stage 5 · Deployment, documentation and verification

Prerequisites for local preparation: Stage 4 review and approval to prepare the release. Publication also requires rights/credits confirmation, noncommercial free-tier eligibility, a rotated key, approval of a separate sanitized public repo/default branch, and explicit deployment permission. Read Architecture §§3, 6 and the [release runbook](PAGES_RELEASE.md).

1. **S5-01** Prepare a new public release tree locally from reviewed current files with fresh history, allowlisted manifests, credits and README runbook. Scan the exact tree, generated site and new Git history with a pinned secret scanner in redacted mode. Review actual staged paths. Preserve original upstream locally. Pin official actions by SHA, configure free standard runner and artifact/storage limits. Do not upload before review.
2. **S5-02** Add checks.yml for unprivileged PR tests and pages.yml for scheduled/manual ingestion and deployment. Configure protected github-pages environment, distinct job permissions, shared concurrency and durable-state recovery per §3. Validate production config locally and in Actions. Manually dispatch after approval, then verify the scheduled run and its public snapshot. Exercise failure/recovery in an isolated test destination before promotion.
3. **S5-03** Record production URL, run links, elapsed time, valid/invalid counts, version and checksum. Measure 7-day then 30-day expected vs started vs valid vs deployed runs (8 expected/day over complete UTC days), snapshot age distribution, p50/p95 build duration with n, payload bytes, coverage and actual billed amount. Distinguish scheduler gaps from upstream and deploy failures. Report UX timing with device/browser/network and repetitions. Cite the measurement window for each portfolio claim.

```sh
python -m pytest -q -m "not live"
python -m ruff check backend scripts tests
gitleaks dir --redact --no-banner .
gitleaks git --redact --no-banner .
gh workflow run pages.yml
gh run list --workflow pages.yml --limit 5
```

Run Git scans on the **fresh release repository**, not as a claim that upstream history is clean. Use `gh run watch RUN_ID --exit-status` with the returned/identified run ID. Fetch deployed data with `curl -fLsS "$SITE_URL/data/latest.json" -o .tmp/deployed.json` in the release runner shell (SITE_URL is the verified Pages base), then `python -m scripts.build_snapshot --validate .tmp/deployed.json`. Compare its snapshot_id to the run manifest and test hash navigation at the real Pages subpath. Accept valid deployment, scheduled and manual evidence, failure drill, suitable budget settings and usable Replay. Record future measurements as pending until observed. Roll back from the last reviewed compatible release, disable a malfunctioning schedule, and keep serving the last valid data with its real age. **Stop for Stage 5 sign-off.**

## Later milestones · individually approved

| ID | Prerequisite and deliverable | Verification and stop |
|---|---|---|
| L-01 | Freeze a reference batch. Perturb wind speed/direction by declared physically motivated amounts, recompute full-batch ranks and publish top-k overlap, rank correlation and change in points. | Test zero perturbation equals baseline and wrapping works. Label ranges as sensitivity, record calm/tie handling. Review before UI exposure. |
| L-02 | After L-01, precompute a compact Scenario Lab grid in Python. Add controlled sliders for supported scenarios. Sample plume contours only after unit and contour checks. | Validate each selectable result against the Python engine. Browser parity is required before introducing browser-side physics. Hide module on rollback. |
| L-03 | Once contracts stabilize, expose a typed engine interface, CLI and downloadable snapshot/evaluation artifacts, measured cold/warm benchmarks and additional licensed historical cases. | Round-trip CLI vs batch fixtures, verify hashes and reproduce benchmark environment. Interview willing scientific/geospatial users, record consented task outcomes and changes. |
| L-04 | Independent research only with enough licensed history for multi-season train/validation/test and adequate coverage after lagging. Predict Delhi PM2.5 using past PM, weather, fires and raw transport. | Compare persistence, seasonal mean, regularized regression and a small tree model with/without physics. Chronological holdout, lag-only features available at prediction time, split gaps covering feature horizon, training-only preprocessing. Report MAE/RMSE, n and split dates against baselines. Stop if coverage or out-of-time performance is insufficient. |
