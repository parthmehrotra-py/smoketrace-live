"""Bounded HTTPS fetches with credential-safe errors and no redirects."""

import zlib
from contextlib import closing
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException, HTTPSConnection
from time import monotonic, sleep

_MAX_BYTES = 4 * 1024 * 1024
_USER_AGENT = "SmokeTrace-Live-V2/1"
# Per socket operation on the compressed path, where providers can stall between chunks.
_SLOW_TIMEOUT = 20


class ProviderError(RuntimeError):
    def __init__(self, provider, code, *, counts=None):
        super().__init__(f"{provider}: {code}")
        self.provider = provider
        self.code = code
        self.counts = counts


def _retry_delay(value, attempt):
    if value is not None:
        try:
            return max(0, int(value))
        except ValueError:
            try:
                when = parsedate_to_datetime(value)
                return max(0, (when - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    return 2 ** attempt


def _get_once(host, path, timeout):
    # http.client does not log URLs or follow redirects. Keep wire debugging off.
    with closing(HTTPSConnection(host, timeout=timeout)) as connection:
        connection.set_debuglevel(0)
        connection.request("GET", path, headers={"User-Agent": _USER_AGENT})
        response = connection.getresponse()
        if response.status != 200:
            return response.status, response.getheader("Retry-After"), b""
        length = response.length
        body = response.read(_MAX_BYTES + 1)
        if len(body) > _MAX_BYTES:
            return 413, None, b""
        if length is not None and len(body) != length:
            raise HTTPException("Incomplete provider body")
        return 200, None, body


def _limit(sock, deadline):
    """Cap the next socket operation by the time left; stop once there is none."""
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError
    # A fully read response may already have closed its socket.
    if sock is not None and sock.fileno() != -1:
        sock.settimeout(min(_SLOW_TIMEOUT, remaining))


def _get_compressed(host, path, deadline):
    """Like _get_once, but asks for gzip and checks the deadline between chunks."""
    timeout = max(0.001, min(_SLOW_TIMEOUT, deadline - monotonic()))
    with closing(HTTPSConnection(host, timeout=timeout)) as connection:
        connection.set_debuglevel(0)
        connection.request("GET", path, headers={"User-Agent": _USER_AGENT, "Accept-Encoding": "gzip"})
        # Keep the socket: the connection drops its reference for close-delimited replies.
        sock = connection.sock
        _limit(sock, deadline)
        response = connection.getresponse()
        if response.status != 200:
            return response.status, response.getheader("Retry-After"), b""
        encoding = (response.getheader("Content-Encoding") or "identity").strip().lower()
        if encoding not in ("identity", "gzip"):
            raise HTTPException("Unsupported content encoding")
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
        length, received, body = response.length, 0, bytearray()
        while True:
            _limit(sock, deadline)
            chunk = response.read1(65536)
            if not chunk:
                break
            received += len(chunk)
            if received > _MAX_BYTES:
                return 413, None, b""
            if inflater is not None:
                # max_length stops inflation one byte past the limit.
                chunk = inflater.decompress(chunk, _MAX_BYTES + 1 - len(body))
                if inflater.unused_data:
                    raise HTTPException("Data after compressed body")
            body += chunk
            if len(body) > _MAX_BYTES:
                return 413, None, b""
        if (length is not None and received != length) or (inflater is not None and not inflater.eof):
            raise HTTPException("Incomplete provider body")
        return 200, None, bytes(body)


def get_bytes(provider, host, path, *, deadline=None, compressed=False):
    """Allow at most two retries inside the caller's monotonic time budget.

    compressed=True is for large, slow responses: gzip, longer socket waits, chunked reads.
    """
    if deadline is None:
        deadline = monotonic() + 40
    code = "deadline_exceeded"
    for attempt in range(3):
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        try:
            if compressed:
                status, retry_after, body = _get_compressed(host, path, deadline)
            else:
                status, retry_after, body = _get_once(host, path, min(10, remaining))
        except (OSError, HTTPException, zlib.error):
            # The caught exception may contain the request path. Never chain it.
            code, retry_after = "network_error", None
            # Socket timers can fire a clock tick before the deadline they were cut to.
            if compressed and monotonic() >= deadline - 0.1:
                code = "deadline_exceeded"
        else:
            if status == 200:
                if monotonic() > deadline:
                    raise ProviderError(provider, "deadline_exceeded")
                return body
            code = f"http_{status}"
            if status != 429 and not 500 <= status < 600:
                break
        if attempt < 2:
            delay = _retry_delay(retry_after, attempt)
            if monotonic() + delay >= deadline:
                break
            sleep(delay)
    raise ProviderError(provider, code)
