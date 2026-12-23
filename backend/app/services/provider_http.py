"""Bounded HTTPS fetches with credential-safe errors and no redirects."""

from contextlib import closing
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException, HTTPSConnection
from time import monotonic, sleep

_MAX_BYTES = 4 * 1024 * 1024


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
        connection.request("GET", path, headers={"User-Agent": "SmokeTrace-Live-V2/1"})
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


def get_bytes(provider, host, path, *, deadline=None):
    """Allow at most two retries inside the caller's monotonic time budget."""
    if deadline is None:
        deadline = monotonic() + 40
    code = "deadline_exceeded"
    for attempt in range(3):
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        try:
            status, retry_after, body = _get_once(host, path, min(10, remaining))
        except (OSError, HTTPException):
            # The caught exception may contain the request path. Never chain it.
            code, retry_after = "network_error", None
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
