import gzip
import io
import json
import zlib
from datetime import date, datetime, timezone
from http.client import HTTPResponse
from urllib.parse import parse_qs, urlsplit

import pytest

from backend.app.services import firms_client, openmeteo_client, provider_http
from backend.app.services.provider_http import ProviderError

TARGET_AT = datetime(2026, 12, 12, tzinfo=timezone.utc)
HEADER = b"latitude,longitude,acq_date,acq_time,frp,satellite,instrument,confidence\n"
ROW = b"30.1,75.2,2026-12-11,8,12.5,N20,VIIRS,n\n"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "generated-test-key")

    def unexpected(*args, **kwargs):
        pytest.fail("Offline test attempted an actual network connection")

    monkeypatch.setattr(provider_http, "HTTPSConnection", unexpected)


def test_recent_rolling_window_and_counters(monkeypatch):
    body = HEADER + ROW + ROW + (
        b"30.2,75.2,2026-12-12,0000,0,N20,VIIRS,\n"
        b"30.2,75.2,2026-12-10,0000,5,N20,VIIRS,h\n"
        b"30.3,75.2,2026-12-12,0001,5,N20,VIIRS,h\n"
        b"34.1,75.2,2026-12-11,0000,5,N20,VIIRS,n\n"
    )

    def fake_get(provider, host, path, **kwargs):
        assert provider == "firms" and host == "firms.modaps.eosdis.nasa.gov"
        assert path.endswith("/VIIRS_NOAA20_NRT/73.5,27,79,33/3/2026-12-10")
        return body

    monkeypatch.setattr(firms_client, "get_bytes", fake_get)
    result = firms_client.fetch_recent(TARGET_AT)
    assert result.counts == firms_client.FireCounts(received=6, accepted=2, duplicate=1, excluded=3)
    assert [fire["acquired_at"] for fire in result.fires] == ["2026-12-11T00:08:00Z", "2026-12-12T00:00:00Z"]
    assert [fire["confidence"] for fire in result.fires] == ["n", None]
    assert len({fire["id"] for fire in result.fires}) == 2


def test_header_only_is_a_valid_empty_result(monkeypatch):
    monkeypatch.setattr(firms_client, "get_bytes", lambda *args, **kwargs: HEADER)
    result = firms_client.fetch_recent(TARGET_AT)
    assert result.fires == []
    assert result.counts == firms_client.FireCounts()


@pytest.mark.parametrize("body", [b"", b"<html>Error</html>", b"Invalid MAP_KEY", b"latitude,longitude\n"])
def test_invalid_headers_fail_instead_of_quiet(body, monkeypatch):
    monkeypatch.setattr(firms_client, "get_bytes", lambda *args, **kwargs: body)
    with pytest.raises(ProviderError, match="invalid_header"):
        firms_client.fetch_recent(TARGET_AT)


@pytest.mark.parametrize(("bad_row", "reason"), [
    (ROW.replace(b"12.5", b"NaN"), "invalid_number"),
    (ROW.replace(b"12.5", b""), "invalid_number"),
    (ROW.replace(b"12.5", b"-1"), "invalid_number"),
    (ROW.replace(b"11,8", b"11,2400"), "invalid_time"),
    (ROW.removesuffix(b",n\n") + b"\n", "invalid_columns"),
    (ROW.replace(b"12.5", b"15"), "conflicting_duplicate"),
    (b'"unterminated', "invalid_csv"),
])
def test_a_mixed_batch_fails_with_reason_counts(bad_row, reason, monkeypatch):
    monkeypatch.setattr(firms_client, "get_bytes", lambda *args, **kwargs: HEADER + ROW + bad_row)
    with pytest.raises(ProviderError, match="invalid_records") as error:
        firms_client.fetch_recent(TARGET_AT)
    assert error.value.counts.invalid == {reason: 1}
    assert error.value.counts.accepted == 1


def test_archive_uses_standard_product_and_full_utc_day(monkeypatch):
    def fake_get(provider, host, path, **kwargs):
        assert path.endswith("/VIIRS_SNPP_SP/73.5,27,79,33/1/2026-12-11")
        return HEADER + ROW

    monkeypatch.setattr(firms_client, "get_bytes", fake_get)
    batch = firms_client.fetch_archive(date(2026, 12, 11), 1, product="VIIRS_SNPP_SP")
    assert batch.counts.accepted == 1
    with pytest.raises(ValueError, match="standard VIIRS"):
        firms_client.fetch_archive(date(2026, 12, 11), 1, product=firms_client.LIVE_PRODUCT)


def test_adapter_rejects_naive_or_fractional_hours():
    for bad_time in (TARGET_AT.replace(tzinfo=None), TARGET_AT.replace(minute=1)):
        for fetch in (firms_client.fetch_recent, openmeteo_client.fetch_wind):
            with pytest.raises(ValueError, match="whole UTC hour"):
                fetch(bad_time)


@pytest.fixture
def wind_payload():
    return {
        "utc_offset_seconds": 0,
        "latitude": 28.6,
        "longitude": 77.2,
        "hourly_units": {"time": "iso8601", "wind_speed_10m": "m/s", "wind_direction_10m": "°"},
        "hourly": {
            "time": ["2026-12-11T23:00", "2026-12-12T00:00"],
            "wind_speed_10m": [2.0, 0.0],
            "wind_direction_10m": [90, 0],
        },
    }


@pytest.mark.parametrize(("from_deg", "towards_deg"), [(0, 180), (359, 179), (180, 0), (360, 180)])
def test_wind_uses_exact_utc_hour_and_flips_once(from_deg, towards_deg, wind_payload, monkeypatch):
    wind_payload["hourly"]["wind_direction_10m"][1] = from_deg

    def fake_get(provider, host, path, **kwargs):
        assert host == "api.open-meteo.com"
        url = urlsplit(path)
        assert url.path == "/v1/forecast"
        assert parse_qs(url.query) == {
            "latitude": ["28.6139"], "longitude": ["77.209"],
            "hourly": ["wind_speed_10m,wind_direction_10m"], "wind_speed_unit": ["ms"],
            "timezone": ["GMT"], "past_days": ["1"], "forecast_days": ["1"],
        }
        return json.dumps(wind_payload).encode()

    monkeypatch.setattr(openmeteo_client, "get_bytes", fake_get)
    result = openmeteo_client.fetch_wind(TARGET_AT)
    assert result.valid_at == TARGET_AT
    assert result.model_wind() == {"speed_ms": 0, "dir_deg": towards_deg}
    assert result.from_deg == from_deg
    assert (result.grid_lat, result.grid_lon) == (28.6, 77.2)


@pytest.mark.parametrize(("section", "field", "value"), [
    ("hourly_units", "wind_speed_10m", "km/h"),
    ("hourly_units", "wind_direction_10m", "rad"),
    ("hourly", "wind_speed_10m", [2, float("nan")]),
    ("hourly", "wind_speed_10m", [2, -1]),
    ("hourly", "wind_direction_10m", [90, None]),
    ("hourly", "wind_direction_10m", [90, 361]),
    ("hourly", "time", ["2026-12-11T23:00", "2026-12-12T01:00"]),
    ("hourly", "time", ["2026-12-12T00:00", "2026-12-12T00:00"]),
    (None, "utc_offset_seconds", 19800),
])
def test_wind_rejects_invalid_required_sample(section, field, value, wind_payload, monkeypatch):
    node = wind_payload if section is None else wind_payload[section]
    node[field] = value
    monkeypatch.setattr(openmeteo_client, "get_bytes", lambda *args, **kw: json.dumps(wind_payload).encode())
    with pytest.raises(ProviderError, match="invalid_wind"):
        openmeteo_client.fetch_wind(TARGET_AT)


@pytest.mark.parametrize(("statuses", "delays"), [
    ([429, 503, 200], [3, 2]),
    ([503, 503, 503], [1, 2]),
    ([401], []),
    ([302], []),
])
def test_retry_and_no_redirect(statuses, delays, monkeypatch):
    results = iter(statuses)
    sleeps, calls = [], []

    def get(*args):
        status = next(results)
        calls.append(status)
        return status, "3" if status == 429 else None, b"ok"

    monkeypatch.setattr(provider_http, "_get_once", get)
    monkeypatch.setattr(provider_http, "sleep", sleeps.append)
    if statuses[-1] == 200:
        assert provider_http.get_bytes("test", "example.org", "/") == b"ok"
    else:
        with pytest.raises(ProviderError, match=f"http_{statuses[-1]}"):
            provider_http.get_bytes("test", "example.org", "/")
    assert sleeps == delays
    assert calls == statuses


def test_retry_after_beyond_deadline_does_not_sleep(monkeypatch):
    monkeypatch.setattr(provider_http, "_get_once", lambda *args: (429, "120", b""))
    monkeypatch.setattr(provider_http, "sleep", lambda delay: pytest.fail("Unexpected retry"))
    with pytest.raises(ProviderError, match="http_429"):
        provider_http.get_bytes("test", "example.org", "/")


def test_transport_closes_https_connection_without_context_manager(monkeypatch):
    body = b"provider data"

    class Response(io.BytesIO):
        status = 200
        length = len(body)

    class Connection:
        closed = False

        def set_debuglevel(self, level):
            assert level == 0

        def request(self, method, path, *, headers):
            assert method == "GET"
            assert path == "/data"
            assert headers["User-Agent"].startswith("SmokeTrace-Live-V2/")

        def getresponse(self):
            return Response(body)

        def close(self):
            self.closed = True

    connection = Connection()
    monkeypatch.setattr(provider_http, "HTTPSConnection", lambda *args, **kwargs: connection)
    assert provider_http.get_bytes("test", "example.org", "/data") == body
    assert connection.closed


class FakeSocket:
    """Feeds real http.client response parsing from bytes."""

    def __init__(self, stream):
        self.stream = stream
        self.timeouts = []

    def makefile(self, mode):
        return self.stream

    def fileno(self):
        return 3

    def settimeout(self, value):
        self.timeouts.append(value)


def serve(monkeypatch, body, *, headers=(), length="actual", stream=None, status="200 OK"):
    """Replace HTTPSConnection; return what each connection was asked to do."""
    lines = [f"HTTP/1.1 {status}", *headers]
    if length == "actual":
        length = len(body)
    if length is not None:
        lines.append(f"Content-Length: {length}")
    head = ("\r\n".join(lines) + "\r\n\r\n").encode()
    seen = []

    class Connection:
        def __init__(self, host, timeout):
            self.sock = FakeSocket(stream(head) if stream else io.BytesIO(head + body))
            seen.append({"timeout": timeout, "sock": self.sock})

        def set_debuglevel(self, level):
            assert level == 0

        def request(self, method, path, *, headers):
            seen[-1]["headers"] = headers

        def getresponse(self):
            response = HTTPResponse(self.sock)
            response.begin()
            return response

        def close(self):
            seen[-1]["closed"] = True

    monkeypatch.setattr(provider_http, "HTTPSConnection", Connection)
    monkeypatch.setattr(provider_http, "sleep", lambda delay: None)
    return seen


def fetch_compressed(**kwargs):
    return provider_http.get_bytes("test", "example.org", "/data", compressed=True, **kwargs)


def assert_fetch_fails(code, attempts, seen, **kwargs):
    with pytest.raises(ProviderError) as error:
        fetch_compressed(**kwargs)
    assert error.value.code == code
    assert error.value.__cause__ is None and error.value.__context__ is None
    assert len(seen) == attempts
    assert all(connection["closed"] for connection in seen)


PLAIN = b"provider data " * 20000
PACKED = gzip.compress(PLAIN)
GZIP = ("Content-Encoding: gzip",)


def chunked(data, size=1000):
    pieces = [data[i:i + size] for i in range(0, len(data), size)]
    return b"".join(b"%x\r\n%s\r\n" % (len(piece), piece) for piece in pieces) + b"0\r\n\r\n"


@pytest.mark.parametrize(("body", "options"), [
    (PACKED, {"headers": GZIP}),
    (PACKED, {"headers": ("Content-Encoding: GZIP",), "length": None}),
    (chunked(PACKED), {"headers": (*GZIP, "Transfer-Encoding: chunked"), "length": None}),
    (PLAIN, {}),
    (PLAIN, {"headers": ("Content-Encoding: identity",)}),
])
def test_compressed_fetch_returns_the_plain_body(body, options, monkeypatch):
    seen = serve(monkeypatch, body, **options)
    result = fetch_compressed()
    assert result == PLAIN and type(result) is bytes
    assert len(seen) == 1 and seen[0]["closed"]
    assert seen[0]["headers"] == {"User-Agent": "SmokeTrace-Live-V2/1", "Accept-Encoding": "gzip"}
    assert seen[0]["timeout"] == 20
    assert max(seen[0]["sock"].timeouts) == 20


@pytest.mark.parametrize(("body", "options"), [
    (PACKED, {"headers": ("Content-Encoding: br",)}),
    (PACKED, {"headers": ("Content-Encoding: gzip, gzip",)}),
    (b"not gzip at all", {"headers": GZIP}),
    (PACKED[:-8] + bytes(8), {"headers": GZIP}),
    (PACKED[:len(PACKED) // 2], {"headers": GZIP}),
    (PACKED + b"extra", {"headers": GZIP}),
    (PACKED + PACKED, {"headers": GZIP}),
    (PACKED, {"headers": GZIP, "length": len(PACKED) + 1}),
    (PLAIN, {"length": len(PLAIN) + 1}),
    (chunked(PACKED)[:-20], {"headers": (*GZIP, "Transfer-Encoding: chunked"), "length": None}),
])
def test_bad_compressed_responses_are_retried_network_errors(body, options, monkeypatch):
    seen = serve(monkeypatch, body, **options)
    assert_fetch_fails("network_error", 3, seen)


@pytest.mark.parametrize(("body", "headers"), [
    (gzip.compress(bytes(1001)), GZIP),
    (bytes(1001), ()),
])
def test_oversized_body_is_413(body, headers, monkeypatch):
    monkeypatch.setattr(provider_http, "_MAX_BYTES", 1000)
    seen = serve(monkeypatch, body, headers=headers)
    assert_fetch_fails("http_413", 1, seen)


def test_compressed_size_is_bounded_too(monkeypatch):
    # Stored blocks: the wire body is larger than what it inflates to.
    body = gzip.compress(bytes(990), compresslevel=0)
    assert len(body) > 1000
    monkeypatch.setattr(provider_http, "_MAX_BYTES", 1000)
    assert_fetch_fails("http_413", 1, serve(monkeypatch, body, headers=GZIP))


def test_body_exactly_at_the_limit_is_accepted(monkeypatch):
    monkeypatch.setattr(provider_http, "_MAX_BYTES", 1000)
    serve(monkeypatch, gzip.compress(bytes(1000)), headers=GZIP)
    assert fetch_compressed() == bytes(1000)


def test_decompression_bomb_is_never_inflated_past_the_limit(monkeypatch):
    produced = []
    real = zlib.decompressobj

    class Spy:
        def __init__(self, wbits):
            self.inner = real(wbits)

        def decompress(self, data, max_length=0):
            out = self.inner.decompress(data, max_length)
            produced.append(len(out))
            return out

        unused_data = property(lambda self: self.inner.unused_data)
        eof = property(lambda self: self.inner.eof)

    bomb = gzip.compress(bytes(40 * 1024 * 1024))
    assert len(bomb) < 100_000
    monkeypatch.setattr(provider_http.zlib, "decompressobj", Spy)
    seen = serve(monkeypatch, bomb, headers=GZIP)
    assert_fetch_fails("http_413", 1, seen)
    assert sum(produced) == 4 * 1024 * 1024 + 1


def test_compressed_error_status_is_not_read(monkeypatch):
    seen = serve(monkeypatch, b"", status="401 Unauthorized")
    assert_fetch_fails("http_401", 1, seen)


@pytest.mark.parametrize("stalls", [False, True])
def test_trickling_body_stops_at_the_deadline(stalls, monkeypatch):
    clock = [1000.0]
    reads = []
    monkeypatch.setattr(provider_http, "monotonic", lambda: clock[0])

    class Trickle(io.BytesIO):
        def read1(self, size=-1):
            reads.append(clock[0])
            assert len(reads) < 100, "deadline ignored"
            if stalls and len(reads) == 5:
                # A blocked recv ends when its socket timeout, set just before, expires.
                clock[0] += seen[-1]["sock"].timeouts[-1]
                raise TimeoutError("path with secret")
            clock[0] += 7
            return super().read1(1)

    seen = serve(monkeypatch, b"x" * 500, stream=lambda head: Trickle(head + b"x" * 500))
    assert_fetch_fails("deadline_exceeded", 1, seen, deadline=1030.0)
    assert clock[0] == pytest.approx(1030 if stalls else 1035)
    assert len(reads) == 5
    assert seen[0]["sock"].timeouts[-5:] == [20, 20, 16, 9, 2]


def test_default_fetch_is_unchanged(monkeypatch):
    calls = []

    def get(host, path, timeout):
        calls.append(timeout)
        return 200, None, b"ok"

    monkeypatch.setattr(provider_http, "_get_once", get)
    monkeypatch.setattr(provider_http, "_get_compressed", lambda *args: pytest.fail("Unrequested gzip"))
    assert provider_http.get_bytes("test", "example.org", "/") == b"ok"
    assert calls == [10]


def test_default_request_sends_no_accept_encoding(monkeypatch):
    seen = serve(monkeypatch, PACKED, headers=GZIP)
    assert provider_http.get_bytes("test", "example.org", "/data") == PACKED
    assert seen[0]["headers"] == {"User-Agent": "SmokeTrace-Live-V2/1"}
    assert seen[0]["timeout"] == 10
