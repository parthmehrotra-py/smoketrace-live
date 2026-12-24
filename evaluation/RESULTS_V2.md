# V2 check against measured PM2.5: results

Run on 24 December 2026 under [rules fixed in advance](PROTOCOL_V2.md) (commit 97afd5e). Machine-readable summary: [report_v2.json](report_v2.json).

**On days when the model says Delhi's air passed more fire, measured PM2.5 was usually higher, in both seasons. The model was not shown to do better than total fire radiative power (FRP), or to add information beyond weather and the day before in both seasons.** This is an association. It does not show that smoke caused a reading.

## Main results

Spearman correlation with the Delhi PM2.5 value, with 95% intervals.

| Number | 2025, 53 days | 2026, 46 days |
|---|---|---|
| **v2 influence** | **0.512 [0.037, 0.673]** | **0.563 [0.033, 0.784]** |
| Fire count | 0.425 [−0.172, 0.813] | 0.587 [−0.039, 0.866] |
| Total FRP | 0.402 [−0.201, 0.813] | 0.630 [0.012, 0.858] |
| v1 total | 0.345 [−0.208, 0.617] | 0.623 [0.005, 0.831] |
| Stagnation | 0.158 [−0.410, 0.520] | 0.299 [−0.144, 0.578] |
| Previous PM2.5 | 0.837 [0.497, 0.926] | 0.813 [0.462, 0.891] |

| Claim fixed in advance | 2025 | 2026 | Outcome |
|---|---|---|---|
| v2 rises and falls with PM2.5 | 0.512 [0.037, 0.673] | 0.563 [0.033, 0.784] | Holds in both seasons |
| v2 does better than total FRP (difference) | 0.110 [−0.499, 0.569] | −0.066 [−0.508, 0.526] | Not shown |
| v2 adds information beyond weather and the day before (partial correlation) | 0.227 [−0.202, 0.488] | 0.310 [0.146, 0.656] | Not shown; above zero in 2026 only |

## Read these with the results

- The first claim passes narrowly. Both lower limits are close to zero.
- Previous-day PM2.5 is far stronger in both seasons. In 2026 total FRP, v1 total and fire count all have higher estimates than v2.
- Part of the 2025 correlation is a shared rise through the season.
- "Not shown" does not mean "no effect". About 50 linked days per season give wide intervals.

## Coverage

2025 used 53 of 59 days and 38 of 39 stations. 2026 used 46 of 59 days and 32 stations. The archive has network-wide gaps in 2026, the longest from 23 to 27 October. No weather model was missing. Heat sources removed: 385 of 14,396 detections in 2025 and 428 of 14,243 in 2026.

## Limits of the fire inputs

- Fires are searched only between 73.5-79°E and 27-33°N, while air paths can run further. Fires outside that area are missed.
- A path stops where it leaves the wind grid (72-80°E, 26-34°N), so some paths are shorter than 48 hours.

## Time stamps: found after the results were seen

OpenAQ's general rule is that a time stamp marks the end of a period. The script puts each reading in the hour its stamp falls in, so a reading ending exactly on the hour counts in the next hour. A reviewer moved every stamp back by one second and recalculated:

| | 2025 | 2026 |
|---|---|---|
| Linked days | 52 | 44 |
| v2 influence | 0.519 [0.047, 0.675] | 0.588 [0.031, 0.795] |
| v2 minus total FRP | 0.102 [−0.522, 0.565] | −0.018 [−0.451, 0.625] |
| Partial correlation | 0.245 [−0.221, 0.491] | 0.347 [0.133, 0.671] |

No outcome changes. The original numbers stay the main result, because the results had already been seen and the corrected estimates are slightly kinder to v2.

## Sensitivity

For information only, as fixed in advance. The top area is compared only on days with an area at least two models agree on, except for single-model runs.

| Setting | 2025 | Same top area | 2026 | Same top area |
|---|---|---|---|---|
| Spread 5% | 0.491 | 35 of 44 | 0.566 | 30 of 36 |
| Spread 15% | 0.516 | 38 of 46 | 0.568 | 33 of 39 |
| 1 h either side | 0.499 | 38 of 44 | 0.569 | 36 of 39 |
| 6 h either side | 0.525 | 35 of 46 | 0.580 | 32 of 39 |
| ERA5 only | 0.449 | 42 of 53 | 0.573 | 34 of 46 |
| GFS only | 0.499 | 34 of 53 | 0.496 | 32 of 46 |
| ICON only | 0.464 | 32 of 53 | 0.596 | 30 of 46 |

## Readings of the rules, chosen before any correlation was computed

- Stagnation uses hourly values in (target − 24 h, target], wind halfway between 10 m and 100 m, and only ERA5 and GFS, because ICON has no mixing height.
- Previous PM2.5 uses the same stations and rules as the day itself.
- ICON alone keeps the mixing height filled from the other models, as in the main run.
- The bootstrap uses the sequence of linked days, so days either side of a gap count as neighbours.

## Checks

- Two runs, and a third by the reviewer, gave identical output.
- Two separate recalculations of the statistics matched. A reviewer rebuilt PM2.5, v2 influence, fire count, total FRP and stagnation without the evaluation script, and all 99 days matched. The v1 total and the sensitivity runs were not rebuilt independently.
- Still open: HYSPLIT, the IITM Decision Support System series and a 0.5° wind grid.

## Reproduce

```sh
python -m scripts.evaluate_v2 fetch --fires <folder of saved FIRMS CSV files>
python -m scripts.evaluate_v2 run --output .tmp/eval-v2/out
```

Fires need a FIRMS key to download. The folder must hold CSV files named `VIIRS_NOAA20_SP_2025-MM-DD_N.csv` and `VIIRS_NOAA20_NRT_2026-MM-DD_N.csv`, where `MM` is 10 or 11 and `N` is any number. PM2.5 comes from the [OpenAQ public archive](https://docs.openaq.org/aws/about) without a key. Station readings and daily values are not published, because reuse terms are set by each provider.
