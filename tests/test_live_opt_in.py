import os
from datetime import datetime, timezone
from time import monotonic

import pytest

from backend.app.services import firms_client, openmeteo_client
from backend.app.services.provider_http import ProviderError


@pytest.mark.live
@pytest.mark.skipif(
    os.environ.get("SMOKETRACE_LIVE_OPT_IN") != "1",
    reason="Requires explicitly authorized verification with a rotated FIRMS key",
)
def test_live_adapters():
    if not os.environ.get("FIRMS_MAP_KEY", "").strip():
        pytest.fail("FIRMS_MAP_KEY must be provided in the environment", pytrace=False)
    target_at = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    deadline = monotonic() + 75
    try:
        # Validate weather first so an outage there does not consume a FIRMS request.
        wind = openmeteo_client.fetch_wind(target_at, deadline=deadline)
        batch = firms_client.fetch_recent(target_at, deadline=deadline)
    except ProviderError as error:
        pytest.fail(str(error), pytrace=False)
    except Exception:
        pytest.fail("Unexpected adapter error; review offline with sanitized inputs", pytrace=False)
    assert wind.valid_at == target_at
    assert batch.counts.accepted == len(batch.fires)
    print(f"FIRMS ok: {batch.counts.accepted}/{batch.counts.received} accepted; "
          f"Open-Meteo ok: {wind.valid_at.isoformat()}, wind in m/s")
