"""Build the repeated heat source catalogue from the detections of START..END."""

import argparse
import re
from pathlib import Path

from backend.app.models import heat_sources
from backend.app.services import firms_client
from backend.app.services.provider_http import ProviderError
from backend.app.snapshot import atomic_write
from backend.app.snapshot_v2 import canonical
from scripts.build_v2 import _date


def _saved(folder, product):
    """The saved FIRMS responses of one product, named PRODUCT_YYYY-MM-DD_N.csv."""
    name = re.compile(rf"{product}_[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}_[0-9]+\.csv")
    paths = sorted(p for p in Path(folder).iterdir() if name.fullmatch(p.name))
    if not paths:
        raise ValueError("No saved files for this product")
    return [p.read_bytes() for p in paths]


def build(start, end, product, from_csv=None):
    """The catalogue file's bytes, checked by the loader."""
    if from_csv is None:
        batch = firms_client.fetch_range(start, end, product)
    else:
        batch = firms_client.parse_range(_saved(from_csv, product), start, end, product)
    content = canonical({
        "schema_version": heat_sources.SCHEMA_VERSION, "rule": heat_sources.RULE,
        "period_start": start.isoformat(), "period_end": end.isoformat(), "product": product,
        "reference_count": len(batch.fires),
        "points": heat_sources.source_points(batch.fires),
    }) + b"\n"
    catalogue = heat_sources.parse(content)
    repeated = catalogue.split(batch.fires)[1]
    print(f"{len(batch.fires)} detections, {len(catalogue.points)} source points, "
          f"{len(repeated)} repeated")
    return content


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=_date)
    parser.add_argument("end", type=_date)
    parser.add_argument("--product", required=True, choices=firms_client.WINDOW_PRODUCTS)
    parser.add_argument("--from-csv", type=Path, help="Directory of saved FIRMS CSV files; no network")
    parser.add_argument("--output", type=Path, default=heat_sources.DATA_FILE)
    args = parser.parse_args(argv)
    try:
        atomic_write(build(args.start, args.end, args.product, args.from_csv), args.output)
    except (OSError, ValueError, ProviderError) as error:
        # Never print upstream bodies, paths or parser context.
        safe = str(error) if isinstance(error, ProviderError) else type(error).__name__
        if type(error) is ValueError:
            safe = f"ValueError: {error}"
        parser.exit(1, f"Build failed ({safe}).\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
