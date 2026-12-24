"""NASA FIRMS VIIRS ingestion. Recent and standard archive products are explicit."""

import csv
import io
import math
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256

from ..config import LIVE_BBOX, REFERENCE_TIME, require_utc_hour
from .provider_http import ProviderError, get_bytes

_HOST = "firms.modaps.eosdis.nasa.gov"
_PROVIDER = "firms"
LIVE_PRODUCT = "VIIRS_NOAA20_NRT"
_ARCHIVE_PRODUCTS = {"VIIRS_NOAA20_SP", "VIIRS_SNPP_SP", "VIIRS_NOAA21_SP"}
# The NOAA-20 products a 48 h window may use, standard first.
WINDOW_PRODUCTS = ("VIIRS_NOAA20_SP", "VIIRS_NOAA20_NRT")
_CHUNK_DAYS = 5
_AVAILABILITY_COLUMNS = ["data_id", "min_date", "max_date"]
_REQUIRED = {"latitude", "longitude", "acq_date", "acq_time", "frp", "satellite", "instrument"}


@dataclass
class FireCounts:
    received: int = 0
    accepted: int = 0
    duplicate: int = 0
    excluded: int = 0
    invalid: dict[str, int] = field(default_factory=dict)

    def reject(self, reason):
        self.invalid[reason] = self.invalid.get(reason, 0) + 1


@dataclass
class FireBatch:
    product: str
    bbox: tuple
    window_start: datetime
    window_end: datetime
    fires: list[dict]
    counts: FireCounts


def _parse_row(row, identity_prefix):
    try:
        lat = float(row["latitude"])
        lon = float(row["longitude"])
        frp = float(row["frp"])
    except (TypeError, ValueError):
        return None, "invalid_number"
    if not (-90 <= lat <= 90 and -180 <= lon <= 180 and math.isfinite(frp) and frp >= 0):
        return None, "invalid_number"

    date, hhmm = row["acq_date"], row["acq_time"]
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date) or not re.fullmatch(r"[0-9]{1,4}", hhmm):
        return None, "invalid_time"
    try:
        acquired = datetime.strptime(date + hhmm.zfill(4), "%Y-%m-%d%H%M").replace(tzinfo=timezone.utc)
    except ValueError:
        return None, "invalid_time"

    satellite, instrument = row["satellite"].strip().upper(), row["instrument"].strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{1,20}", satellite) or instrument != "VIIRS":
        return None, "invalid_sensor"
    confidence = row.get("confidence", "").strip().lower()
    timestamp = acquired.isoformat().replace("+00:00", "Z")
    identity = f"{identity_prefix}|{satellite}|{instrument}|{timestamp}|{lat}|{lon}"
    return {
        "id": sha256(identity.encode()).hexdigest(),
        "lat": lat,
        "lon": lon,
        "frp": frp,
        "confidence": confidence if confidence in {"l", "n", "h"} else None,
        "acquired_at": timestamp,
        "acq_time_hours": (acquired - REFERENCE_TIME).total_seconds() / 3600,
        "satellite": satellite,
        "instrument": instrument,
    }, acquired


def _parse_csv(body, product, bbox, start, end, *, recent):
    counts = FireCounts()
    west, south, east, north = bbox
    seen = {}
    fires = []
    try:
        reader = csv.DictReader(io.StringIO(body.decode("utf-8-sig")), strict=True)
        fields = reader.fieldnames or []
        if not _REQUIRED.issubset(fields) or len(set(fields)) != len(fields):
            raise ProviderError(_PROVIDER, "invalid_header", counts=counts)
        for row in reader:
            counts.received += 1
            if None in row or any(value is None for value in row.values()):
                counts.reject("invalid_columns")
                continue
            fire, acquired = _parse_row(row, product)
            if fire is None:
                counts.reject(acquired)
                continue
            previous = seen.get(fire["id"])
            if previous is not None:
                if previous == row:
                    counts.duplicate += 1
                else:
                    counts.reject("conflicting_duplicate")
                continue
            seen[fire["id"]] = row
            in_window = start < acquired <= end if recent else start <= acquired < end
            if in_window and west <= fire["lon"] <= east and south <= fire["lat"] <= north:
                fires.append(fire)
                counts.accepted += 1
            else:
                counts.excluded += 1
    except (csv.Error, UnicodeError):
        counts.reject("invalid_csv")
    if counts.invalid:
        raise ProviderError(_PROVIDER, "invalid_records", counts=counts)
    return FireBatch(product, bbox, start, end, fires, counts)


def require_key():
    """The FIRMS key from the environment, or a sanitized error before any request."""
    key = os.environ.get("FIRMS_MAP_KEY", "").strip()
    if not key:
        raise ProviderError(_PROVIDER, "missing_key")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise ProviderError(_PROVIDER, "invalid_key_format")
    return key


def _get_area(product, first_day, days, deadline):
    key = require_key()
    bbox = ",".join(str(value) for value in LIVE_BBOX)
    path = f"/api/area/csv/{key}/{product}/{bbox}/{days}/{first_day.isoformat()}"
    return get_bytes(_PROVIDER, _HOST, path, deadline=deadline)


def _fetch(product, start, end, *, recent, deadline):
    # A dated query cannot shift if a retry crosses UTC midnight.
    last_day = end.date() if recent else (end - timedelta(days=1)).date()
    days = (last_day - start.date()).days + 1
    body = _get_area(product, start.date(), days, deadline)
    return _parse_csv(body, product, LIVE_BBOX, start, end, recent=recent)


def fetch_recent(target_at, *, deadline=None):
    """Fetch the NOAA-20 NRT observations in (target_at - 48 h, target_at]."""
    require_utc_hour(target_at)
    return _fetch(LIVE_PRODUCT, target_at - timedelta(hours=48), target_at, recent=True, deadline=deadline)


def parse_recent(body, target_at):
    require_utc_hour(target_at)
    return _parse_csv(
        body, LIVE_PRODUCT, LIVE_BBOX, target_at - timedelta(hours=48), target_at, recent=True
    )


def fetch_archive(start_date, days, *, product="VIIRS_NOAA20_SP", deadline=None):
    """Fetch a standard VIIRS historical product for 1–5 whole UTC days."""
    if product not in _ARCHIVE_PRODUCTS or not 1 <= days <= 5:
        raise ValueError("Archive requires a standard VIIRS product and 1–5 days")
    start = datetime.combine(start_date, time.min, timezone.utc)
    return _fetch(product, start, start + timedelta(days=days), recent=False, deadline=deadline)


def _require_window_product(product):
    if product not in WINDOW_PRODUCTS:
        raise ValueError("Window requires a NOAA-20 VIIRS product")


def fetch_window(target_at, product, *, deadline=None):
    """Fetch one named product's observations in (target_at - 48 h, target_at]."""
    require_utc_hour(target_at)
    _require_window_product(product)
    return _fetch(product, target_at - timedelta(hours=48), target_at, recent=True, deadline=deadline)


def parse_window(body, target_at, product):
    require_utc_hour(target_at)
    _require_window_product(product)
    return _parse_csv(
        body, product, LIVE_BBOX, target_at - timedelta(hours=48), target_at, recent=True
    )


def fetch_range(start_date, end_date, product, *, deadline=None):
    """Fetch whole UTC days start_date..end_date in requests of at most five days."""
    _require_window_product(product)
    if end_date < start_date:
        raise ValueError("Range ends before it starts")
    def bodies():
        first = start_date
        while first <= end_date:
            days = min(_CHUNK_DAYS, (end_date - first).days + 1)
            yield _get_area(product, first, days, deadline)
            first += timedelta(days=days)

    return parse_range(bodies(), start_date, end_date, product)


def parse_range(bodies, start_date, end_date, product):
    """Merge CSV bodies into one batch of whole UTC days; a repeated row counts once."""
    _require_window_product(product)
    if end_date < start_date:
        raise ValueError("Range ends before it starts")
    start = datetime.combine(start_date, time.min, timezone.utc)
    end = datetime.combine(end_date, time.min, timezone.utc) + timedelta(days=1)
    counts, merged = FireCounts(), {}
    for body in bodies:
        batch = _parse_csv(body, product, LIVE_BBOX, start, end, recent=False)
        counts.received += batch.counts.received
        counts.duplicate += batch.counts.duplicate
        counts.excluded += batch.counts.excluded
        for fire in batch.fires:
            previous = merged.get(fire["id"])
            if previous is None:
                merged[fire["id"]] = fire
                counts.accepted += 1
            elif previous == fire:
                counts.duplicate += 1
            else:
                counts.reject("conflicting_duplicate")
    if counts.invalid:
        raise ProviderError(_PROVIDER, "invalid_records", counts=counts)
    return FireBatch(product, LIVE_BBOX, start, end, list(merged.values()), counts)


def _parse_availability(body, product):
    try:
        rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig")), strict=True))
        if not rows or rows[0] != _AVAILABILITY_COLUMNS or any(len(row) != 3 for row in rows):
            raise ValueError
        matching = [row for row in rows[1:] if row[0] == product]
        if len(matching) != 1:
            raise ValueError
        dates = matching[0][1:]
        if not all(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text) for text in dates):
            raise ValueError
        first, last = (date.fromisoformat(text) for text in dates)
        if first > last:
            raise ValueError
        return first, last
    except (csv.Error, ValueError):
        pass
    raise ProviderError(_PROVIDER, "invalid_availability")


def data_availability(product, *, deadline=None):
    """(first date, last date) FIRMS reports for a product."""
    _require_window_product(product)
    key = require_key()
    path = f"/api/data_availability/csv/{key}/{product}"
    return _parse_availability(get_bytes(_PROVIDER, _HOST, path, deadline=deadline), product)


def choose_product(target_at, availability):
    """The first product whose dates cover every UTC date of the window.

    availability maps a product name to (first date, last date).
    """
    require_utc_hour(target_at)
    start = (target_at - timedelta(hours=48)).date()
    for product in WINDOW_PRODUCTS:
        first, last = availability(product)
        if first <= start and target_at.date() <= last:
            return product
    raise ProviderError(_PROVIDER, "window_not_available")
