# Stage 5 pre-publication review · 2026-12-12

| Item | Recorded state |
|---|---|
| Repository | https://github.com/parthmehrotra-py/SMOKETRACE cloned into the initially empty dedicated workspace. The enclosing unrelated Git tree was excluded. |
| Baseline | origin/main and local main at 8971365ccb6cf360531cabed502758660beb5f4f, “Update README.md”. |
| Approval | The owner approved the Stage 4 empirical run and requested Stage 5 preparation and testing. Publication requires a separate approval. |
| Current stage | V2 Stage E (evaluation) is done. Stage F (release) is next. Publication requires separate approval. |
| Security | Tracked key default removed from the current tree. Original Git history still contains the revoked credential. The replacement was passed only to the verification process and the temporary handoff file was cleared. |

## V2 release, Stage F

- **Built:** `latest.yml` builds, validates and publishes `latest.json` to the `latest-data` branch every 3 hours. The site is hosted on Vercel and the `pages.yml` schedule is removed.
- **First run on GitHub:** 25 December 2026, started by hand, [passed](https://github.com/parthmehrotra-py/smoketrace-live/actions/runs/51804513253). 90 detections, 7 supported, all three weather models. Latest loaded on the live site at 1440 px and 390 px with no browser errors. A scheduled run has not been checked yet.

## V2 evaluation, Stage E evidence · 2026-12-24

Scope: [SPEC_V2.md](SPEC_V2.md) Stage E, PM2.5 check. Status: complete and awaiting owner review.

- **Rules first.** [PROTOCOL_V2.md](../evaluation/PROTOCOL_V2.md) was committed and pushed (2e5d6dd) before any PM2.5 value was read. Commit IDs changed on 25 December 2026, when the history was rewritten to correct the author email and tidy commit messages and project notes. Dates and code did not change.
- **Result.** [RESULTS_V2.md](../evaluation/RESULTS_V2.md). v2 influence rises and falls with Delhi PM2.5 in both seasons (0.512 and 0.563, lower limits 0.037 and 0.033). Not shown to beat total FRP, or to add information beyond weather and the day before in both seasons.
- **Review.** An independent rebuild matched on all 99 days. One finding, how archive time stamps are read, changes no outcome and is reported beside the original numbers.
- **No key needed.** PM2.5 came from the OpenAQ public archive.
- **Open:** HYSPLIT, the IITM series and a 0.5° wind grid.
- **Dark theme** added to the site. It follows the system until the visitor chooses. A stored choice may flash briefly in Firefox.

**Next task after owner review:** Stage F, release. Publishing needs owner approval.

## V2 website, Stage D evidence · 2026-12-24

Scope: [SPEC_V2.md](SPEC_V2.md) Stage D, plus the approved heat source rule. Status: complete and awaiting owner review. Nothing is published.

- **Added** the season map, date choice, 48-hour slider, ranked areas, Latest and How it works, in `site/`. MapLibre GL 5.24.2 and Anek Latin are self-hosted. Leaflet, Motion and Barlow are gone. The page reads only files built in advance.
- **Repeated heat sources.** `python -m scripts.build_heat_sources 2026-10-01 2026-11-30 --product VIIRS_NOAA20_NRT` flags 428 of 14,243 detections from 409 source points. The model is now `trajectory-ensemble-3`.
- **Check of that rule** on 14,396 NOAA-20 standard detections, October and November 2025, where FIRMS labels other static land sources (type 2). It flagged 385, of which 234 carry the label, out of 251 labelled: 61% of flagged, 93% of labelled. A 1 km radius gave 27% of flagged with the detection's own neighbourhood, so 0.4 km was chosen on these data. This is not an independent test of the radius. The labelled CSVs and the comparison script are not in the repository.
- **Season rebuilt.** 59 of 61 days: 52 agree, 2 disagree (6 October, 13 November), 5 with no fire near a path (11, 12, 13, 17 and 30 October). 16 November stays the default: 455 of 858 supported, Panipat first with 34%. One Panipat detection holds 87% of that area's influence, and the page says so. Paths and passing models are identical to the earlier build; only the left-out detections differ.
- **Review.** A separate read-only review found no wrong number, key exposure or broken view. Its four findings (legend wording, one-detection note, how the check was reported, a warning that could carry over to Latest) are fixed.
- **Slider.** 4x CPU throttle, 40 moves, hardware GPU: median 20 to 27 ms, maximum 34 ms. Software rendering misses the 50 ms target (median 62 to 83 ms), as did one run on a busy machine. Not measured on a phone.
- **Not checked:** a physical phone, Firefox, Safari, a screen reader, and `latest.json` from a real run.
- **Before publishing:** review how India's external boundary appears, and switch the Pages workflow from v1 to v2 (Stage F).

## V2 model, Stage C evidence · 2026-12-24

Scope: [SPEC_V2.md](SPEC_V2.md) Stage C. Status: complete. The figures below are the first season build, before repeated heat sources were left out; see Stage D.

- **Added** `backend/app/snapshot_v2.py` (schema 2 and validator) and `scripts/build_v2.py` with `latest`, `day DATE`, `range START END`, `validate` and `compare`. Any date from 2020 can be chosen.
- **Regression case.** 13 November 2024 09:00 UTC: 763 detections, 190 supported, 298,586 bytes raw and 72,814 gzip. The same inputs give the same snapshot id.
- **Index.** Records each day's models, missing models, product, hash and any failed rebuild. Days that are incomplete, built within 24 hours of the target, or built from inputs the date no longer calls for are rebuilt on the next run.
- **Real wind check.** One 14-day block for 1 to 14 November 2026 downloaded and parsed for ERA5 (44.6 s), GFS (1.9 s) and ICON (1.8 s). The block limit is now 180 s.
- **v1 comparison, 13 November 2024.** Top 20 overlap 0 of 20. All 20 of v1's detections are passed by at least one v2 model.
- **Review.** A separate read-only review found no key leak and no wrong numbers. It found four medium issues in incomplete, early and failed days and in the tests. All are fixed.
- **Tests.** `python -B -m pytest -q -p no:cacheprovider --ignore=tests/browser`, run in two parts, returned 412 passed and 1 skipped. `tests/browser` returned 10 passed. Ruff passed.
- **2026 season.** `range 2026-10-01 2026-11-30` built 59 of 61 days, all with ERA5, GFS and ICON and `VIIRS_NOAA20_NRT`: 54 agree, 1 disagree (13 November), 4 with no fire near a path (11, 12, 13 and 30 October). 12.6 MB raw. The default day is 16 November: 463 of 877 detections supported, Panipat first with 33% of influence and 3 of 3 models.
- **Missing days.** 1 and 2 October. FIRMS reported the standard product to 30 September 2026 and near-real-time from 1 October, so neither covers their 48-hour windows.
- **Checks.** The validator passed all 59 files. A separate script using only the published files found no mismatch in hashes, windows, support flags, counts, area totals, shares or order. Gitleaks found nothing.
- **Interrupted once.** Windows refused to replace a file at 13 November, probably because another program had it open. `atomic_write` now retries for about 3 seconds. Finished days were kept.
- **Accuracy issue, resolved in Stage D: fixed heat sources.** Near-real-time data does not mark industrial heat. 610 of 14,187 detections lie within about 1 km of detections on at least 5 dates spanning at least 21 days, a pattern that fits kilns, factories or power plants. This is a screening rule and no site was confirmed. They hold more than 20% of the influence on 14 of the 55 days with a finding, and 3% on the default day. Removing them changes scientific output and needs owner approval.
- **Known limit.** A forced rebuild can replace a complete day with an incomplete one. It is flagged, and the next `range` run repairs it.

## V2 model, Stage B evidence · 2026-12-24

Scope: [SPEC_V2.md](SPEC_V2.md) Stage B. Status: complete and awaiting owner review. No snapshot or page uses it yet. v1 modules and fixtures are unchanged.

- **Added** `trajectory.py` (54 back-trajectories), `influence.py` (scores, agreement, areas) and `districts.py` with `districts.json` (125 districts; India ODbL 1.0, Pakistan public domain).
- **Rule change from the approved spec.** A model now counts for an area only if one of its paths passes a fire there. The 13 November result did not change.
- **Independent reproduction.** A reviewer rebuilt the method without the project's model code. For 13 November 2024, all 54 paths and 763 detections matched (influence within 4e-12 relative), with the same passing models, agreement and fragile flags.
- **Review findings, all fixed.** The fragile check tested only the strongest detection. Boundary rounding moved 13 of 8,863 November 2024 detections to another district; at 5 decimals it moves none. Several tests could not fail; 12 deliberate breakages are now all caught.
- **Real case.** 13 November 2024 09:00 UTC with ERA5, GFS and ICON: 190 of 763 detections supported by at least two models. Muktsar, Sangrur and Mansa have all three models. With GFS, ICON and ECMWF: 169 of 763, and the same three districts have all three. This is one date and not validation.
- **Tests.** `python -B -m pytest -q -p no:cacheprovider --ignore=tests/browser` returned 276 passed and 1 skipped. `tests/browser` returned 10 passed. Ruff passed.
- **Repository.** Work continues at the private `parthmehrotra-py/smoketrace-live`, started from a clean tree without the earlier history. Commit and push after each stage.

**Next task after owner review:** Stage C, snapshot v2.

## V2 model, Stage A evidence · 2026-12-24

Scope: [SPEC_V2.md](SPEC_V2.md) Stage A, approved by the owner on 2026-12-24. Status: complete locally and awaiting owner review. No v1 score, snapshot or page uses this code yet.

- **Added** `backend/app/services/wind_grid.py`. It fetches hourly 10 m and 100 m wind and mixing height on a 9 × 9 grid for the 48 hours before a target, from GFS, ICON and ECMWF (live) or ERA5, GFS and ICON (historical). One failed model is reported. Fewer than two is an error.
- **ICON has no mixing height.** It is returned as missing, never zero. Stage B must fill it from the other models and say so.
- **Transport.** The first live fetch failed because Open-Meteo sometimes sends slowly: one uncompressed 289 KB GFS response took 68 s, and a later one took 2 s. `provider_http.get_bytes` gained an opt-in `compressed=True` with size limits and a deadline. FIRMS and the v1 wind client do not use it.
- **Live check.** One run for 2026-12-23 19:00 UTC returned all three models in 34.6 s with no failures. This is one run, not a reliability measurement.
- **Independent wind check.** Adapter ERA5 against the bundled `era5_wind.nc`, 10 m wind, 225 matching node-hours, 2 to 4 November 2024: median vector difference 0.020 m/s, maximum 0.047 m/s. A reversed sign would give a median of 3.65 m/s.
- **Tests.** `python -B -m pytest -q -p no:cacheprovider --ignore=tests/browser` returned 211 passed and 1 skipped (opt-in live FIRMS test). `tests/browser` returned 10 passed. Ruff passed. The two existing dependency warnings persist.
- **Review.** A separate read-only review found two low-severity issues. A deeply nested malformed response could abort the ensemble; this is fixed and tested. A server that sends headers very slowly can overrun the deadline (8 s against 3 s in a local test); this remains open.
- **Fixtures.** Four recorded responses for 2024-11-13 09:00 UTC, with checksums and credit in `tests/fixtures/wind_grid/README.md`.

**Next task after owner review:** Stage B, the back-trajectory and influence model.

## Stage 5 local evidence

- 2026-12-15. Implemented the approved map explorer with a collapsible ranking list, previous/next and swipe selection, local timestamps, and expandable score details. The description uses the stored angular difference and travel estimate. The dashed guide represents distance. The preview uses the 05:00 UTC observation snapshot (62 of 62 accepted). All 62 displayed scores matched the snapshot at 375, 900 and 1440 px in Chromium. Verified a touch swipe, list pagination, final selection and real tiles. The offline suite passed 82 tests with one live test deselected and the two existing warnings using `python -m pytest -q -m "not live"`. The 21-file local package passed Gitleaks. Owner review is next. Publishing remains gated.

- 2026-12-15. Simplified the map workspace and rankings, added locally licensed Barlow Condensed for the wordmark, and removed the pointer spotlight. The local preview at `.tmp/minimal-review` uses the December 12 snapshot (54 accepted of 56 received), marked stale. Chromium loaded real tiles at 375, 1280 and 1440 px. Keyboard selection reached rank 54 on both Live layouts. Research and About fit each width. Run `python -m pytest -q -m "not live"` with the project Chromium installation. All 81 offline tests passed with the two existing dependency warnings. Ruff and the preview Gitleaks scan passed. Next step is owner review before publication.

- The second frontend review adds a selectable distance guide, larger score readout, and Motion 12.23.24 transitions with reduced-motion support. Motion and its MIT license ship inside the static package. The new preview in `.tmp/atlas-final` contains 17 files (534,462 bytes) and passed Gitleaks. All 81 offline tests passed. A separate Chromium check toggled the guide, selected ranks, confirmed Motion loaded, and rendered real map tiles at 1440 and 375 px. The preview opens on Replay for design review. Publication awaits owner approval.

- Owner-requested frontend revision, 2026-12-12. The map and ranked list now share numbered detections, and the map displays receptor wind and a geographic grid. The selected detection shows its original three point contributions. The revised package passed 81 offline tests and a redacted artifact scan. Chromium rendered the packaged Replay with OpenStreetMap tiles at 1440 px and 375 px and also exercised the tile-outage fallback. The updated local preview is in `.tmp/frontend-review`. Publication still requires owner approval.

- Prepared pinned GitHub Actions workflows and a [release runbook](PAGES_RELEASE.md). Release packaging starts with an allowlist. Previously published health and Live snapshots are validated together before processing. Recovery preserves the last good data and records the failed input attempt. Simulated rollback and bootstrap checks ran locally.
- 81 offline tests passed, including Chromium on the packaged site at a nested path. Ruff and actionlint passed. The two existing Python dependency warnings persist.
- The local Pages preview contains 15 files totaling 437,746 bytes and passed a redacted Gitleaks scan. The preview serves Replay without a Live file. The clean-history candidate is exported separately from the local development checkout and reviewed against the same package allowlist.
- Public-destination permissions, GitHub-hosted runs, production URLs, cost and scheduler measurements require a real approved deployment. Those results are pending.

## Stage 4 evidence

- **Ground-station run.** The [results](../evaluation/RESULTS.md) record correlations and exclusions. Both runs returned identical CSV and JSON from the checksummed local manifest, and SciPy reproduced all evaluable correlations independently. November 2024 had zero matching station days, July 2025 had 9 and November 2025 had 7. Three July days reported daily means of exactly zero. A post hoc sensitivity excluded them and is reported separately. Research displays the aggregate results locally. Raw station values and the daily table remain local pending archive-specific redistribution verification.

- **S4-01** implemented the frozen-input backtest in `scripts/backtest.py`. The synthetic episode produced four matched UTC days, with identical daily CSV and report JSON across two runs. Coverage and preprocessing proposals are in `evaluation/PROTOCOL.md`. FIRMS standard-product metadata, ERA5 catalogue coverage and the ITO ground-station identity are established at source level. NASA date/region retrieval and per-window PM2.5 coverage and reuse still need verification. The OpenCity ITO metadata request returned HTTP 403.
- **S4-02** added recovery bundles with `--run-id` and explicit bootstrap or previous state. Tests covered timeout, malformed input, bootstrap failure, stale-candidate refusal, an upserted run ID, bounded history and byte-for-byte preservation across separate runner directories. Failed deployment was simulated by keeping the prior directory canonical. Real publication remains Stage 5.
- **S4-03** added evaluation coverage and the aggregate study results to Research. System Health associates the previous successful snapshot with the latest reported attempt, source states, row counts and run duration.
- **Verification:** 76 offline tests passed, including Chromium, with one live test deselected. The deterministic backtest output comparison, Ruff, JavaScript syntax and whitespace checks passed. The two previously recorded dependency warnings remain.

## Stage 3 evidence

- **S3-01** built a static Leaflet workspace with Live, Replay, Research and About using relative URLs. Live distinguishes active, quiet, stale, unsupported and unavailable snapshots. Selections work from the candidate list and the map with the keyboard. System Health reports snapshot and provider times. Run history remains Stage 4 scope.
- **S3-02** shipped a versioned Replay manifest and a validated six-detection synthetic case with bundled ERA5 wind and Copernicus credit. No historical FIRMS dataset was added. The Replay test verifies the recorded checksum and reproduces candidate values and weather from repository inputs.
- **S3-03** Chromium browser tests passed on a nested project path with FastAPI stopped. Coverage includes phone and desktop layout, keyboard marker and list selection, reduced motion, tile failure, contribution labels and no browser requests to provider APIs. Manually inspected the Replay at 1440 px and 375 px with real OpenStreetMap tiles and visible attribution. The full offline suite returned 66 passed, one live test deselected and the two existing dependency warnings.

## Stage 2 evidence

- **S2-01** extracted the complete batch ranking. Golden nonempty scores, raw concentrations and candidate order matched. The legacy API still returns 15 list entries and all GeoJSON features. Empty input now returns an empty ranking. All-zero and equal-span plume credit remains as recorded in the golden fixtures.
- **S2-02** implemented the v1 snapshot builder and validator with versioned provenance, UTC freshness, exact points and atomic file replacement. The CLI fixture built and validated a two-detection snapshot. Tests cover quiet output, deterministic fixture bytes, invalid input preserving the last valid bytes, and blocking fixture output under the site tree. Live build support was exercised offline with provider fixtures in this stage.
- **S2-03** verified synthetic and ERA5 Replay against the local API. Both produced six rank-matched entries with explicit labels for synthetic detections and wind provenance. A separate CLI run built the six-detection ERA5 Replay snapshot.
- **Verification:** 58 offline tests passed, with the live test deselected and the two previously recorded dependency warnings. Ruff passed. CI publication and static frontend work are later stages.

## Stage 1 live provider verification

- **Combined live check passed.** `python -B -m pytest -q -s -m live tests/test_live_opt_in.py` ran one test and passed in 3.22 s. FIRMS accepted 25 of 25 returned NOAA-20 NRT observations under the configured rolling 48-hour window. Open-Meteo returned the exact requested receptor hour, 2026-12-12 06:00 UTC, with wind in m/s.
- The first Open-Meteo attempt exposed a transport bug because Python's HTTPSConnection has no context-manager interface. The shared transport now closes the connection through contextlib.closing. Verification after the fix returned 48 offline tests passed and Ruff passed.

## Stage 1 evidence

- **S1-01** captured nine golden cases from baseline before editing application code. Commit `623d921` records scores, raw concentrations, stable order, top-15 and all-feature behavior, and the legacy empty exception. The current code matches those cases. The FIRMS adapter accepts header-only data. Snapshot-level quiet handling belongs to Stage 2.
- **S1-02** made local Replay explicit with synthetic or bundled ERA5 wind and narrowed CORS to the documented local frontend origins. Failure-path tests checked a generated sentinel against exception text, traceback and captured logs. A separate scan confirmed the historical literal is absent from current text files. The bundled ERA5 Git blob matches the baseline.
- **S1-03** added separate FIRMS NRT and archive adapters, exact UTC filtering, row and error counts, and receptor-hour Open-Meteo wind in m/s. NRT uses the inclusive dated Area API request so retries cannot shift the calendar window. Both adapters use standard-library HTTPS with bounded retries and no redirects.
- **Verification in clean Python 3.13.1 environment.** `python -m pytest -q -ra -m "not live"` returned 47 passed, 1 deselected. `python -m ruff check backend tests`, `python -m pip check`, `git diff --check` and the Replay inline JavaScript syntax check passed. The test run emitted a Starlette httpx deprecation warning and a NumPy binary-size warning during ERA5 testing. The ERA5 test returned the expected result and a separate direct interpolation with runtime warnings promoted to errors also passed. The live test skipped with opt-in disabled.

## Stage 0 baseline observations

- Injected bundled FIRE_EVENTS and WIND_FIELD into the original router with its default target, bypassing network acquisition. Ranked output was F3 0.845, F2 0.841, F1 0.840, F4 0.794, F5 0.148, F6 0.092. These are software regression observations on synthetic inputs.
- Empty list raised ValueError at min(). One fire with FRP set to zero returned concentration_relative = 1.0. The source applies the same zero-span rule to equal positive concentrations.
- Bundled ERA5 interpolated at the default target and hour 81 returned 1.65 m/s towards 138.4°. The NetCDF Git blob is 690e19cb0d02ccd64bbb70595a1b1a8f45a5c7f2. Synthetic WIND_FIELD is separately fixed at 3.2 m/s towards 135°.
- A literal credential default exists in tracked config. Its validity was not tested. Historical FIRMS requests, exception fallback, split ranking, unit ambiguity and localhost coupling are documented with owning files in Architecture §1.

## Owner decisions and blockers

1. Approve the release destination and confirm rights to republish the team code and selected assets, including Open-Meteo noncommercial eligibility. Publication remains paused.
2. Review the Stage 4 empirical results and missing November 2024 PM2.5 window. The public package contains aggregate results and keeps raw ITO station inputs local.
3. The coefficient-unit discrepancy remains unresolved. Any adjustment needs separate evidence, paired fixtures and approval.

**Next actionable task after publication approval:** push the clean release history to the approved destination, configure Pages and its protected environments, then verify the first manual and scheduled runs.
