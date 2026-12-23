import traceback
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services import firms_client, provider_http
from backend.app.services.provider_http import ProviderError


def test_missing_firms_key_fails_before_transport(monkeypatch):
    monkeypatch.delenv("FIRMS_MAP_KEY", raising=False)
    monkeypatch.setattr(firms_client, "get_bytes", lambda *args, **kwargs: pytest.fail("Unexpected request"))
    with pytest.raises(ProviderError, match="missing_key"):
        firms_client.fetch_recent(datetime(2026, 12, 12, tzinfo=timezone.utc))


@pytest.mark.parametrize("failure", ["transport", "body"])
def test_firms_failure_does_not_expose_key(failure, monkeypatch, caplog, capsys):
    sentinel = uuid4().hex
    monkeypatch.setenv("FIRMS_MAP_KEY", sentinel)

    def response(host, path, timeout):
        assert sentinel in path
        if failure == "transport":
            raise OSError(f"https://{host}{path}")
        return 200, None, f"Invalid MAP_KEY: {sentinel}".encode()

    monkeypatch.setattr(provider_http, "_get_once", response)
    monkeypatch.setattr(provider_http, "sleep", lambda delay: None)
    with pytest.raises(ProviderError) as error:
        firms_client.fetch_recent(datetime(2026, 12, 12, tzinfo=timezone.utc))
    assert error.value.__context__ is None
    captured = capsys.readouterr()
    emitted = (str(error.value), "".join(traceback.format_exception(error.value)), caplog.text,
               captured.out, captured.err)
    assert all(sentinel not in text for text in emitted)


def test_local_replay_and_liveness_work_without_a_provider(monkeypatch):
    monkeypatch.delenv("FIRMS_MAP_KEY", raising=False)
    monkeypatch.setattr(provider_http, "_get_once", lambda *args: pytest.fail("Replay attempted HTTPS"))
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        demo = client.get("/api/demo-case")
        assert demo.status_code == 200
        assert demo.json()["data_source"] == "replay_synthetic"
        assert demo.json()["candidates"][0]["fire_id"] == "F3"
        replay = client.get("/api/demo-case?wind_source=era5")
        assert replay.status_code == 200
        assert replay.json()["data_source"] == "replay_synthetic_fires_era5_wind"
        assert replay.json()["wind"] == {"speed_ms": 1.65, "dir_deg": 138.4}
        assert client.post("/api/attribute?wind_source=era5", json={"target_time_hours": 120}).status_code == 422
        assert client.post("/api/attribute?wind_source=era5", json={"target_lat": 20}).status_code == 422


def test_cors_only_allows_documented_frontend_origins():
    with TestClient(app) as client:
        for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
            response = client.get("/health", headers={"Origin": origin})
            assert response.headers["access-control-allow-origin"] == origin
        response = client.get("/health", headers={"Origin": "https://example.org"})
        assert "access-control-allow-origin" not in response.headers
