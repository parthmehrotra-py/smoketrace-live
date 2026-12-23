# 13 November 2024 regression detections

NASA FIRMS VIIRS NOAA-20 standard product (`VIIRS_NOAA20_SP`), box 73.5-79E, 27-33N.
Open data. Credit: NASA LANCE FIRMS.

`fires.csv` holds the 763 detections in (2024-11-11T09:00Z, 2024-11-13T09:00Z], with the
3 before and 3 after that window that are nearest to it in the source file.

| File | SHA-256 |
|---|---|
| `fires.csv` (LF line ending) | `fdb4cd9124ea49db1ca975aaf709e6c3e21731a72b32e3e88c5624e9eee0aa6a` |
| source `fires-nov2024.csv` (8,863 detections, not committed) | `1927b6d994c5d1a071b0ed2c31414a612dabba2d90216d6ea1736cbb12c28fc1` |

The source file is a derived extract with the columns `id,time,lat,lon,frp_mw`. Here the rows are
rewritten in FIRMS column names so the real parser reads them: `satellite` and `instrument` are
restored as `N20` and `VIIRS`, and `confidence`, which the extract does not keep, is empty. The
parser gives all 763 rows the same IDs as the source.

`fixture.json` names the fire product and wind model set an offline build of this case uses.
Wind for this case is in `../wind_grid`.
