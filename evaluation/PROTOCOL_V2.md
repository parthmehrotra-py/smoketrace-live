# V2 check against measured PM2.5: rules fixed in advance

Written on 24 December 2026, before any PM2.5 value was read for this study and before any v2 number was compared with PM2.5. The commit that adds this file is the record. Only station names, positions and the number of daily files were looked at. Changes after results are seen go in a dated section at the end, with the reason, and the original result stays reported.

**Known before writing:** the v1 study read ITO station data for 1 to 14 November 2025 and is reported in [RESULTS.md](RESULTS.md). The v2 season files for 2026 were built and viewed. The 0.4 km heat source radius was chosen on October and November 2025 fire labels, not on PM2.5.

## Question

On days when the v2 model says the air reaching Delhi passed more fire, was measured PM2.5 in Delhi higher, and does v2 tell us more than simpler numbers do?

This is a check of association. It cannot show that smoke caused a reading.

## Model under test

`trajectory-ensemble-3` exactly as committed: 54 paths from ERA5, GFS and ICON, spread 10% of distance travelled (at least 10 km), 3 hours either side, 48 hours back, target 09:00 UTC (14:30 IST). No setting may change after results are seen.

**Seasons:** 3 October to 30 November in 2025 and in 2026, 59 days each. Each is analysed separately. They are never pooled.

**Fires:** NOAA-20 standard product for 2025, near-real-time for 2026. Repeated heat sources are left out by the same rule in both years, using each season's own detections.

## PM2.5

- **Source:** OpenAQ public archive, stations run by CPCB, DPCC, IMD or IITM whose name places them in Delhi, listed in `stations_v2.json`. Stations in Noida, Faridabad, Gurugram and Bahadurgarh are out, and so is the separate station 8118.
- **Readings:** unit µg/m³, greater than 0 and at most 1,500. If a station reports several PM2.5 sensors, use the one with the most valid hours in that season. An hour counts with at least one valid reading; use the hour's mean.
- **Window:** the 24 hours centred on the target, 21:00 UTC the day before to 21:00 UTC.
- **Station day:** at least 18 valid hours. A station day whose hourly values are all identical is dropped as a stuck instrument.
- **Station:** must have at least 80% of the season's days valid, judged for each season.
- **Delhi value:** the median across valid stations, needing at least 10.

## Numbers compared with PM2.5

| Name | Definition |
|---|---|
| **v2 influence** (tested) | Sum over fires of the model's raw influence, equal weight per weather model |
| Fire count | Detections in the same 48 hours, heat sources left out |
| Total FRP | Sum of their fire radiative power |
| v1 total | Sum of v1's raw plume values for the same fires, with ERA5 10 m wind at the target |
| Stagnation | Minus the mean over the 24 hours before the target of wind speed × mixing height at Delhi, average of the models |
| Previous PM2.5 | The Delhi value for the day before |

Missing inputs drop the day for every number. All correlations in a season use the same days.

## Tests

1. **Main result.** Spearman correlation of each number with PM2.5, for each season, with a 95% interval from a moving-block bootstrap: 7-day blocks, 10,000 resamples, seed 20261224.
2. **Main comparison.** v2 influence minus total FRP, as a difference in Spearman correlation on the same resamples, for each season.
3. **After allowing for weather and persistence.** Partial Spearman correlation of v2 influence with PM2.5, given stagnation and previous PM2.5, with the same bootstrap.

**How it will be worded**

- "v2 rises and falls with PM2.5" only if the interval in test 1 is above zero in both seasons.
- "v2 does better than total FRP" only if the interval in test 2 is above zero in both seasons.
- "v2 adds information beyond weather and the day before" only if the interval in test 3 is above zero in both seasons.
- Anything else is reported as "not shown", with the numbers. If an interval lies below zero, say v2 did worse.

About 60 linked days in each season give wide intervals. "Not shown" does not mean "no effect".

## Sensitivity, for information only

Repeat test 1 for v2 with spread at 5% and 15%, with 1 and 6 hours either side, and with each weather model alone. Report how often the top area stays the same as in the main setting. None of these may replace the main setting.

## Not done

No HYSPLIT comparison, no comparison with the IITM Decision Support System series, and no 0.5° wind grid. These were in the specification and remain open.

## Data handling

Raw station files and the daily table stay local, because reuse terms are set by each provider. The repository gets the script, station list, input checksums, coverage counts and summary statistics. Two runs from the saved inputs must give identical output.
