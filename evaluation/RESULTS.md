# ITO CPCB measured PM2.5 comparison

The arrival-day transport proxy did not consistently outperform the simpler fire baselines. It had the highest correlation in November 2025 and the lowest in July 2025 and in the pooled comparison.

| UTC period, days 1–14 | Matched days | Detection count r / ρ | Total FRP r / ρ | Transport proxy r / ρ |
|---|---:|---:|---:|---:|
| November 2024 | 0 / 14 | — | — | — |
| July 2025 | 9 / 14 | 0.762 / 0.502 | 0.805 / 0.528 | −0.397 / −0.352 |
| November 2025 | 7 / 14 | −0.071 / −0.357 | −0.116 / −0.429 | 0.516 / 0.071 |
| Pooled descriptive | 16 / 42 | 0.857 / 0.802 | 0.878 / 0.800 | 0.846 / 0.662 |

Pearson r and Spearman ρ use the same complete days for all three predictors. The 26 excluded days lacked enough station observations. November 2024 had no ITO files in the selected OpenAQ archive. July 2025 supplied 264 complete measurement hours and November 2025 supplied 218. A UTC day needed at least 18 complete hours. The hourly mean required four unique, finite, nonnegative quarter-hour values. The archive had no row-level QC flag for separate regulatory validation.

The November 2025 transport estimate tracked PM2.5 by Pearson correlation more closely than by rank correlation. The sample is small and spans different months and weather regimes. Pooled values can reflect differences between months. These are exploratory correlations and cannot support a causal attribution or a production accuracy claim.

## Station quality sensitivity

Three matched July days, July 6, 11 and 12, reported a daily mean of exactly zero. All valid hours on those days were zero. The primary protocol keeps finite nonnegative values. Exact-zero days may reflect instrument or archive issues, and the primary correlations warrant caution.

A post hoc sensitivity omitting these three days left 6 July days and 13 pooled days. July transport correlation fell to −0.809 Pearson and −0.676 Spearman. Pooled total FRP was 0.850 / 0.765 and pooled transport was 0.848 / 0.660. The November 2025 results were unaffected. Sensitivity statistics are in the machine-readable Research summary and local `zero-day-sensitivity.json`.

## Inputs and reproducibility

- NASA LANCE FIRMS `VIIRS_NOAA20_SP` supplied 8,863, 198 and 6,931 detections including the warm-up periods, respectively. The Area API requests returned application-valid regional data for all dates. That confirms archive response coverage. Satellite overpasses and cloud cover still affect detection probability. [FIRMS](https://firms.modaps.eosdis.nasa.gov/api/area/) · [NOAA-20 active-fire product](https://doi.org/10.5067/VIIRS/VJ114IMG.002)
- Hourly 10 m winds use bilinear interpolation of the ERA5 u/v components at 28.6139°N, 77.2090°E. Copernicus Climate Change Service information was accessed on 2026-12-12 through Earthmover’s CC BY 4.0 Icechunk archive, snapshot `VKGPX45BPEQJMVZZXZEG`, group `single/temporal`. Each window had 384 verified UTC hours including warm-up. [ERA5 DOI](https://doi.org/10.24381/cds.adbb2d47) · [Icechunk archive](https://registry.opendata.aws/earthmover-era5/)
- CPCB ITO OpenAQ location 5613, sensor 12234753 at 28.628624°N, 77.24106°E, provided the measured quarter-hour records used locally. OpenAQ defers licensing to source providers. The raw and normalized station readings and the daily table stay in the local study directory pending verification of archive-specific redistribution terms. [Station](https://explore.openaq.org/locations/5613) · [OpenAQ terms](https://docs.openaq.org/about/terms)

The frozen manifest in `.tmp/eval-empirical/approved-episodes.json` has SHA-256 `1ff428aaa516068c0c1200d14bd353e572123a9b79861f13ce2ca18e216204c0`. It records archive response hashes, wind provenance and normalized input hashes. Two runs produced byte-identical `daily.csv` and `report.json`.

```sh
python -m scripts.backtest --manifest .tmp/eval-empirical/approved-episodes.json --verify-inputs --output .tmp/eval-empirical/verify
```
