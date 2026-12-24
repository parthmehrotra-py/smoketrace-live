# SmokeTrace v2 specification

Status: **draft 2 for owner approval**, 24 December 2026. Draft 2 replaces the single-model wind ensemble after it failed an accuracy check. No application code has changed. The interactive design mockup is [design/mockup.html](design/mockup.html).

## 1. Goal

Answer one question honestly: **where did Delhi's air come from, and which detected fires could it have passed on the way?**

v2 does not claim that a fire caused pollution, and it does not estimate µg/m³. Model v1 stays available for comparison and its golden fixtures stay unchanged.

## 2. Why v1 needs replacing

| Problem in v1 | Evidence |
|---|---|
| Physically impossible fires rank high | 12 Dec 2026 snapshot: rank 2 scores 80/100 with 94.8 h of travel needed and 30.6 h available. 8 of the top 10 have a timing factor below 0.05. |
| One wind reading covers paths of up to 560 km | Turning that wind by −20° replaced all ten of the 12 Dec top 10. |
| Plume score depends on an arbitrary constant | Changing `1e-300` to `1e-100` changes the 12 Dec rank 1. |
| Plume formula is used far outside its range | The coefficients match Briggs open-country values, documented for about [0.1–10 km](https://ams.confex.com/ams/pdfpapers/110089.pdf). At 300 km v1 gives a 9.8 km vertical spread. The full Briggs form gives 0.85 km. |
| Pooled PM2.5 correlation mostly reflects season | A July/November label alone correlates 0.94 with PM2.5. Within months, fire count falls to −0.04 and transport to 0.47 (n = 16). |

The recorded "coefficient-unit discrepancy" can be closed: `0.08 × x_km^0.894 × 1000` gives metres (80 m at 1 km). The source comment is wrong, the conversion is right.

## 3. Model v2

### Inputs

| Input | Live | Historical |
|---|---|---|
| Fires | FIRMS VIIRS NOAA-20 NRT, previous 48 h | FIRMS VIIRS NOAA-20 SP |
| Wind, 10 m and upper level | GFS, ICON and ECMWF IFS forecasts through Open-Meteo | ERA5, GFS and ICON through Open-Meteo |
| Mixing height | `boundary_layer_height` from GFS and ECMWF | `boundary_layer_height` from ERA5 and GFS |
| Grid | 26–34°N, 72–80°E, 1° spacing, hourly, 81 points | Same |

Checked on 24 December 2026: ERA5, GFS, ICON and ECMWF (`ecmwf_ifs`) all return 10 m and 100 m wind without gaps for the test dates. **ICON has no mixing height.** The adapter reports it as missing. Stage B must fill it from the other models at the same place and hour, and say so. The prototype used a fixed 100 m for ICON.

Fetch the grid in one batched request per model. Developers report that Open-Meteo [counts each location as a call](https://github.com/amelia-m/lspc-weather/pull/248). On that basis a run costs about 243 calls, or 1,944 a day at eight runs, against a [free limit of 10,000 a day and 600 a minute](https://open-meteo.com/en/pricing). Open-Meteo rate-limited rapid elevation requests during testing, so keep the existing retry budget and never fetch from the browser.

### Choosing the data

Requested by the owner on 24 December 2026: use the current year, and allow the date to be changed.

- **Season archive:** one file per day for 1 October to 30 November 2026, target 09:00 UTC (14:30 IST), plus an index of available dates. The 2026 wind archive is complete for ERA5, GFS, ICON and ECMWF (checked 24 December 2026). Fires need a FIRMS key.
- **Default day:** in the latest October–November season built, the day with the most detections supported by at least two models; ties go to the earlier day. Days with a missing weather model are used only if no complete day exists. The page states this rule, so the example is not hand-picked. 13 November 2024 stays as the regression case.
- **Visitors** choose any date in the index, or Latest. The site is static, so a browser never calls a data provider and cannot request a date that has not been built.
- **The owner** can build any other date or range with one command, and later from a manual GitHub Actions run.
- **Models by age:** dates at least 10 days old use ERA5, GFS and ICON. Newer dates use GFS, ICON and ECMWF, because ERA5 arrives late. Each file names its models.
- **Fire product by date:** the standard product when FIRMS reports it available for the whole window, otherwise near-real-time. Never mix the two in one file, and name the one used.
- **Request cost:** fetch wind in blocks of up to 14 days and reuse each block, about 1,215 weighted Open-Meteo calls for the season instead of about 14,800.

### Repeated heat sources

Approved by the owner on 24 December 2026. FIRMS near-real-time data does not mark kilns, factories or power plants. A detection is left out of the ranking when it lies within 0.4 km of a source point: a reference detection whose neighbours within 0.4 km fall on at least 5 dates spanning at least 21 days. The reference period is 1 October to 30 November 2026, and the rule applies to targets from 1 October 2026 on, so a season day is screened with later detections too. Left-out detections stay in the file and are shown separately. This is a screening rule; no site was individually confirmed.

### Method

1. **Trace the air backwards.** Start at Delhi at target hour T and step back 48 h in 15-minute steps, using the average of the wind at both ends of each step (Petterssen method). Interpolate wind linearly in space and time.
2. **Repeat for 54 plausible winds.** Three weather models × two levels (halfway between 10 m and the upper level, and the upper level) × three direction offsets (−30°, 0°, +30°) × three speed factors (0.7, 1, 1.3).
3. **Compare each fire with the air at the right time.** For path *m*, find the distance *d* between fire *i* and the air parcel at the detection time, sampled hourly over ±3 h because a satellite sees only a moment of a burn.
4. **Allow for growing error.** σ = max(10 km, 10% of distance travelled). A path "passes" a fire when d ≤ 2σ, or 20% of distance travelled. NOAA puts total trajectory error at [15–30% of travel distance](https://webarchive.library.unt.edu/eot2008/20090814055303/http:/www.arl.noaa.gov/faq_hg11.php).
5. **Score relative influence**, with mixing height *h* (minimum 100 m) taken at the fire and detection time:

```text
influence_i = FRP_i × mean over paths m, offsets τ of [ exp(−d² / 2σ²) / (2π σ² h) ]
```

This replaces the 50/30/20 weights. Distance, direction and timing are all handled by one comparison.

### Outputs

- **Model agreement**, such as "3 of 3 models". A detection counts when paths from at least two models pass it. An area counts for a model when at least one of that model's paths passes a fire there **and** the area holds at least 5% of that model's influence. The first condition was added in Stage B: without it, a model that passed no fire could still count through near-zero remainders. Agreement is not a probability.
- **Relative influence**, used for ordering only.
- **Fire areas as the main result.** Group detections by real district boundaries ([sources and licences](../backend/app/data/DISTRICTS.md)). The mockup still groups by nearest town, which can put a Rajasthan fire under Sirsa in Haryana; Stage D replaces it. Rank areas, then allow drill-down to detections. The error at 250 km is about 40–75 km, so naming a single field would be false precision.
- **States:** paths agree, paths disagree, no fires near a path, inputs unavailable. "No fires near a path" is a valid result and must be shown plainly.

### Accuracy checks so far

These use a throwaway prototype with provisional settings.

| Check | Result |
|---|---|
| Uniform wind against the exact answer | Exact to 0.01 km over 623 km |
| 15-minute against 3-minute steps, 13 days | At most 0.04% of distance |
| Back 48 h and forward again, 13 days | At most 0.06% of distance |
| ERA5 path against GFS, 12 days | Median 38% of distance apart at 24 h (67 km), 37% at 48 h |
| ERA5 path against ICON, 12 days | Median 30% of distance apart at 24 h (59 km), 31% at 48 h |

The path calculation is correct. **The wind input is the main uncertainty.** To size the ensemble, one weather model was hidden and its path compared with the spread from the others, at 12, 24 and 48 h on 12 days with each model hidden in turn:

| Ensemble | Hidden path covered |
|---|---|
| One model, ±15° (draft 1) | 59 of 108 (55%) |
| Two models, ±30° (basis for draft 2) | 91 of 108 (84%) |

A wider spread always covers more, at the cost of a less specific answer. These 12 days also chose the setting, so repeat the check on other dates.

**Example, 13 November 2024.** All three models put the air over Punjab 24 hours earlier, 225 to 330 km away. They disagree on the order of areas. The Stage B code, with real districts, gives:

| District | Models | Share of modelled influence | Fragile |
|---|---|---|---|
| Muktsar | 3 of 3 | 11% | no |
| Sangrur | 3 of 3 | 10% | no |
| Mansa | 3 of 3 | 7% | no |
| Hanumangarh (Rajasthan) | 2 of 3 | 28% | no |
| Bathinda | 2 of 3 | 6% | yes |
| Faridkot | 2 of 3 | 6% | yes |

With the live model set (GFS, ICON, ECMWF) on the same date, Sangrur, Muktsar and Mansa again have all three models and Hanumangarh again has the largest share (22%). The prototype's order, led by Bathinda, came from grouping by nearest town. The interface must lead with what the models agree on, and show share beside it because the two orders differ.

**Against v1.** On 13 November 2024, v1 and v2 share none of their top 20 detections. All 20 of v1's are passed by at least one v2 model, at v2 ranks 24 to 182. With other wind inputs for v1 the overlap was 0 to 4. This is one date and shows how far the rankings differ, not which is right. An earlier draft 1 figure, that at least 8 of v1's top 20 were near no path on 11 of 13 days, does not hold here and must not be quoted.

### Known limits

- No vertical motion, chemistry, deposition or terrain effects.
- A single high-FRP detection can lift an area. With ERA5 alone, Hisar ranked second on 13 November from two detections. Stage B removes each detection in turn and marks an area fragile when one removal changes its standing.
- Clouds and gaps between satellite passes hide fires.
- The 1° grid is coarse. Test 0.5° before freezing.

## 4. Evaluation

Freeze σ, the ±3 h window and the ensemble **before** opening any PM2.5 results. Commit the frozen settings first so the order is provable.

1. **Path check:** repeat the hidden-model test on new dates. Compare with NOAA HYSPLIT on 20 dates chosen by a fixed rule, if NOAA grants API access.
2. **Official benchmark:** compare daily v2 influence with the stubble-burning share of Delhi PM2.5 estimated by IITM's Decision Support System and printed in CPCB bulletins. Examples are about [30.8% for 13 November](https://cpcb.nic.in/uploads/AQM/AQ-NCR-14112024.pdf) (later revised) and [25.11% for 16 November 2024](https://cpcb.nic.in/uploads/AQM/AQ-NCR-17112024.pdf). This is another model, not a measurement. Use revised values. The daily series still has to be collected.
3. **PM2.5 check:** at least three Delhi stations and two burning seasons (October–November). Report Spearman correlation **within each season**, with block-bootstrap intervals.
4. **Baselines:** fire count, total FRP, yesterday's PM2.5, wind speed with mixing height, and v1.
5. **Sensitivity:** top-area overlap when wind, σ and grid spacing change.

Publish the result whether or not v2 wins. A clear negative result is still a good interview story.

## 5. Interface

### Direction

- **Ground:** a real, quiet basemap in light neutral grey with terrain shading, rivers, main roads and state lines. Esri's cartography guidance is to keep the base [neutral and uncluttered](https://www.esri.com/news/arcuser/0112/less-is-more.html) so the data stands out.
- **Data colours:** three only. Deep blue `#1d4f6e` for air paths and controls, red `#c62a12` for fires that match in place and time, warm grey `#8d8279` for other fires.
- **Map furniture:** scale bar, zoom, legend and visible source credits.
- **Type:** Anek Latin, from an Indian type foundry, for the interface. Noto Sans for map labels. Self-host Anek with its licence.
- **Main interaction:** a 48-hour slider that moves the air back along its paths while matching fires light up.
- **Words first:** a plain sentence states the finding, followed by the ranked areas.
- **One bright element:** the map carries the colour. The panel, controls and text stay neutral.
- **Restraint:** weights 400–600, spacing on a 4 px grid, sentence case, no icons that add nothing. Wind lines move for a few seconds after a change, then stop.
- **Avoid:** dark dashboard with orange accents, floating rounded cards, gradients, glow, score bars and decorative animation.

These rules follow an audit against [unslop](https://github.com/heydamir/unslop) by Damir Sokolovsky (CC BY 4.0). Run its checklist again at the end of Stage D.

### Tools

| Tool | Decision | Reason |
|---|---|---|
| MapLibre GL | Replace Leaflet | Needed to recolour the basemap, shade terrain and keep labels above the data. Pin and self-host it. |
| OpenFreeMap | Use | OpenStreetMap vector tiles, [no key or view limit](https://openfreemap.org), attribution required. No uptime guarantee, so the page must stay usable when tiles fail. |
| AWS Terrain Tiles | Use | Free elevation data for shading, [attribution required](https://registry.opendata.aws/terrain-tiles). |
| Canvas 2D | Use | Draws the moving wind lines from the real wind field. |
| React Bits | Do not use | Its components [need React](https://github.com/DavidHDev/react-bits), which this static site does not use, and its effects are widely recognised. |
| Three.js | Do not use | The data is a flat map. 3D would add weight and make positions harder to read. |
| Motion | Remove | The slider and canvas replace it. |

### Views

1. **Season day** (default as defined in section 3): real 2026 detections with a date picker, replacing the synthetic Replay. This is outside the burning season now, so Latest is often quiet.
2. **Latest:** same layout with data age, stale and unavailable states.
3. **How it works:** method, evaluation, limits, sources and team credits.

### Acceptance

- Works at 375, 768 and 1440 px with no sideways scroll.
- Full keyboard use, visible focus, 44 px targets and WCAG AA text contrast.
- Reduced-motion mode shows still wind lines.
- Map information is also available in the list.
- State lines come from OpenStreetMap. Disputed boundaries are not drawn, and the map area stops at 32.6°N. Review how India's external boundary appears before publishing.
- The list, slider and fire data still work when map tiles are blocked.
- The slider responds within 50 ms on a mid-range phone, measured and recorded.

## 6. Security and release

- Keep the current key handling, redaction, pinned Actions and Gitleaks scan.
- Do not reuse the public repository's history, which contains the old key. Confirm in the FIRMS account that the key is revoked.
- The owner decided on 24 December 2026 to continue this as a personal project without a consent step. Keep the original team credit, and describe the hackathon version as a three-person build. Do not add a licence covering teammates' code. Prefer new code in the release repository: v2 replaces the original model and interface.
- Confirm Open-Meteo's non-commercial terms fit a portfolio site.
- Publishing needs separate approval.

## 7. Build stages

Stop for owner review after each stage.

| Stage | Work | Done when |
|---|---|---|
| A. Wind grid | Batched adapter for three models, validation, frozen fixtures | Bad units, gaps and wrong grid are rejected. One missing model is reported, not hidden. Existing tests pass. |
| B. Paths and ranking | `trajectory.py`, `influence.py`, areas | Uniform wind matches the exact answer. Forward-then-back returns within 1% of distance. Calm, future fires and empty input are covered. v1 fixtures are unchanged. |
| C. Snapshot v2 | New schema, live and dated builds, 2026 season with index, v1/v2 comparison, 13 Nov 2024 regression case | Validator rejects inconsistent data. The build is repeatable from frozen inputs. |
| D. Interface | Mockup direction in `site/` | Section 5 acceptance passes in Chromium. |
| E. Evaluation | Section 4 | Settings commit predates results. Two runs give identical output. |
| F. Release | Clean repo, README, Pages | Owner approves. First manual and scheduled runs are verified. |

New dependencies: none for A–C. Stage D replaces Leaflet with MapLibre GL.

## 8. Keys and accounts

| Service | Needed for | Cost |
|---|---|---|
| NASA FIRMS key, newly issued | Live data and new historical dates | Free |
| OpenAQ key | PM2.5 check, Stage E | Free tier |
| NOAA HYSPLIT registration | Optional path check | Free, approval at NOAA's discretion |
| Open-Meteo | Wind | No key for non-commercial use |

The owner sets keys as environment variables or GitHub secrets. Never paste a key into chat, code or an issue.

## 9. Approval requested

Approving this spec accepts a **change to scientific output** (required by the project rules), the interface direction, and the start of Stage A only.
