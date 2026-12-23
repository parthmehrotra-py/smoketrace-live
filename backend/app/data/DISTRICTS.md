# District boundaries

`districts.json` is built from geoBoundaries gbOpen ADM2 simplified files, taken from
<https://github.com/wmgeolab/geoBoundaries> at commit `8ce2700661a28ee944350e2b329bbabb58d2ff83`.

| Input | Boundary ID | Year | Source | Licence | SHA-256 |
|---|---|---|---|---|---|
| India | IND-ADM2-76128533 | 2021 | Pathways Data Pvt. Ltd., lgdirectory.gov.in | ODbL 1.0 | `d68db39cd3e2d0892af268e2b0454166368ce3b5b8a78fcda63069ec92a641db` |
| Pakistan | PAK-ADM2-60131773 | 2019 | geoBoundaries, Wikipedia | Public domain | `f274cfc377b3b570b6fd620c2911b5e4acd14460f9cb48551747f1d698566f2e` |

Output `districts.json` SHA-256 (LF line ending):
`093e90948550380b86aa18c9ab1390c808d78d955aea2bfa3178e4101892a1ad`

Credit: geoBoundaries (<https://www.geoboundaries.org>). The India boundaries are under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/). `districts.json` is
derived from them: credit the source, and share any publicly used adapted database under ODbL.

## Rebuild

    python -m scripts.build_districts IND.geojson PAK.geojson backend/app/data/districts.json

The script keeps whole districts, with holes, whose polygon bounding box touches the Live fire box
(`LIVE_BBOX`). It rounds to 5 decimals, drops repeated points and empty rings, strips names,
leaves out `DATA NOT AVAILABLE`, and merges the eleven Delhi sub-districts into `Delhi`. Rings
are stored without the closing point. It stops if two districts of one country share a name.

## Rounding

Checked on 24 December 2026 against the unrounded input files, with the same overlap rule and the
Delhi merge, on the 8,863 VIIRS detections of the November 2024 evaluation set. Detections that
changed district:

| Decimals | Changed, of 8,863 | `districts.json` bytes |
|---|---|---|
| 2 | 143 | 500,985 |
| 3 | 13 | 744,511 |
| 4 | 1 | 841,118 |
| 5 | 0 | 935,069 |

Five is the smallest precision with no change in that set. It does not show that no other point
can change.

## Limits

- The India file is from 2021. Malerkotla, created in 2021, is still inside Sangrur.
- The two files are drawn independently, so they can overlap or leave gaps. Where polygons
  overlap, India's file is used first, then the first name in order. A point in a gap has no
  district and is not moved to a neighbour.
- Boundaries are used only to group detections. They imply no position on any border.
