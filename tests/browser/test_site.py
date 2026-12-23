from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from scripts.build_snapshot import _live
from scripts.pages_release import package

playwright = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[2]
PIXEL = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360606060000000050001a5f645400000000049454e44ae426082"
)


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


@pytest.fixture(scope="module")
def static_site(tmp_path_factory):
    root = tmp_path_factory.mktemp("pages")
    package(ROOT / "site", root / "nested/smoketrace")
    handler = partial(QuietHandler, directory=root)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/nested/smoketrace/"
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def console_errors(page, static_site):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: errors.append(request.url) if not request.url.startswith(
        (static_site, "https://tile.openstreetmap.org/")
    ) else None)
    page.route("https://tile.openstreetmap.org/**", lambda route: route.fulfill(content_type="image/png", body=PIXEL))
    yield errors
    assert not errors


def test_missing_live_opens_replay_on_nested_path(page, static_site, console_errors):
    page.goto(static_site)
    playwright.expect(page.locator("#status")).to_have_text("Snapshot unavailable")
    page.get_by_role("link", name="Open historical Replay").click()
    playwright.expect(page.locator("#status")).to_have_text("Synthetic detections")
    playwright.expect(page.locator("#sources")).to_contain_text("Copernicus")
    playwright.expect(page.locator("#ranked button")).to_have_count(6)
    assert page.url == static_site + "#replay"
    page.get_by_text("System health", exact=True).click()
    playwright.expect(page.locator("#health-content")).to_contain_text("bundled ERA5")
    page.get_by_role("link", name="Research", exact=True).click()
    playwright.expect(page.get_by_role("heading", name="Historical evaluation")).to_be_visible()
    playwright.expect(page.get_by_role("row", name="Pooled 16", exact=False)).to_contain_text("0.85 / 0.66")
    page.get_by_role("link", name="About", exact=True).click()
    playwright.expect(page.get_by_text("Team Codevaders", exact=True)).to_be_visible()


def test_mobile_keyboard_selection_and_tile_failure(page, static_site, console_errors):
    page.set_viewport_size({"width": 375, "height": 740})
    page.emulate_media(reduced_motion="reduce")
    page.route("https://tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(static_site + "#replay")
    playwright.expect(page.locator("#tile-status")).to_contain_text("could not load")
    page.keyboard.press("Tab")
    playwright.expect(page.get_by_role("link", name="Skip to candidate list")).to_be_focused()
    page.keyboard.press("Enter")
    playwright.expect(page.locator("#candidates")).to_be_focused()
    button = page.locator("#ranked button").nth(1)
    button.focus()
    page.keyboard.press("Enter")
    playwright.expect(button).to_have_attribute("aria-pressed", "true")
    marker = page.locator('.detection-marker[aria-label="Select detection 3"]')
    marker.focus()
    page.keyboard.press("Enter")
    playwright.expect(page.locator("#ranked button").nth(2)).to_have_attribute("aria-pressed", "true")
    page.get_by_role("button", name="View details").click()
    for label in ("Plume concentration", "Wind alignment", "Travel-time consistency"):
        playwright.expect(page.get_by_text(label, exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")


@pytest.mark.parametrize(("state", "label"), [
    ("active", "Current snapshot"), ("quiet", "Quiet window"), ("stale", "Stale snapshot"),
    ("schema", "Invalid snapshot"), ("fixture", "Invalid snapshot"),
])
def test_live_states(page, static_site, console_errors, state, label):
    data = _live("0" * 40, ROOT / "tests/fixtures/live_ok", datetime(2024, 11, 4, 9, tzinfo=timezone.utc))
    data["dataset_kind"] = "observations"
    page.clock.set_fixed_time(datetime(2024, 11, 4, 16 if state == "stale" else 10, tzinfo=timezone.utc))
    if state == "quiet":
        data.update(state="quiet", candidates=[])
        data["sources"]["fires"]["counts"]["accepted"] = 0
    if state == "schema":
        data["schema_version"] = 2
    if state == "fixture":
        data["dataset_kind"] = "fixture"
    page.route("**/data/latest.json", lambda route: route.fulfill(json=data))
    page.goto(static_site + "#live")
    playwright.expect(page.locator("#status")).to_have_text(label)
    if state in ("active", "stale"):
        playwright.expect(page.locator("#map")).to_be_visible()
        playwright.expect(page.locator("#candidates")).to_be_hidden()
        page.locator("#toggle-list").click()
        assert page.locator("#map").bounding_box()["width"] > 2 * page.locator("#candidates").bounding_box()["width"]
        playwright.expect(page.get_by_role("link", name="OpenStreetMap contributors")).to_be_visible()
    if state == "quiet":
        playwright.expect(page.locator("#wind-inset")).to_contain_text("m/s")
        playwright.expect(page.get_by_role("link", name="Open historical Replay")).to_be_visible()


def test_explorer_navigation_and_details(page, static_site, console_errors):
    page.emulate_media(reduced_motion="reduce")
    page.goto(static_site + "#replay")
    playwright.expect(page.locator("#previous")).to_be_disabled()
    playwright.expect(page.locator("#breakdown")).to_be_hidden()
    page.locator("#next").click()
    playwright.expect(page.locator("#detail-rank")).to_have_text("02")
    playwright.expect(page.locator("#distance")).to_have_text("158.3 km from Delhi")
    page.locator("#toggle-list").click()
    page.locator(".candidate").last.hover()
    playwright.expect(page.locator(".preview")).to_have_attribute("aria-label", "Select detection 6")
    page.locator(".candidate").last.click()
    playwright.expect(page.locator("#next")).to_be_disabled()
    page.keyboard.press("Escape")
    playwright.expect(page.locator("#toggle-list")).to_be_focused()
    page.locator("#details-toggle").click()
    playwright.expect(page.locator("#total")).to_have_text("1.8 / 100")
    page.locator("#previous").click()
    playwright.expect(page.locator("#total")).to_have_text("2.2 / 100")
    page.locator("#reset-map").click()
    playwright.expect(page.locator("#detail-rank")).to_have_text("05")
    page.get_by_role("link", name="Live", exact=True).click()
    playwright.expect(page.locator("#status")).to_have_text("Snapshot unavailable")
    playwright.expect(page.locator("#explanation")).to_be_hidden()
    playwright.expect(page.locator("#toggle-list")).to_be_hidden()


@pytest.mark.parametrize("has_last_good", [False, True])
def test_health_distinguishes_failed_attempt_from_last_good(page, static_site, console_errors, has_last_good):
    snapshot = _live("0" * 40, ROOT / "tests/fixtures/live_ok", datetime(2024, 11, 4, 9, tzinfo=timezone.utc))
    snapshot["dataset_kind"] = "observations"
    previous = {"snapshot_id": snapshot["snapshot_id"]} if has_last_good else None
    attempt = {"outcome": "failed", "finished_at": "2024-11-04T12:05:00Z", "duration_ms": 2000,
               "sources": {"firms": "unavailable", "open_meteo": "ok"}}
    health = {"schema_version": 1, "latest_attempt": attempt, "recent_attempts": [attempt], "last_success": previous}
    if has_last_good:
        page.route("**/data/latest.json", lambda route: route.fulfill(json=snapshot))
    page.route("**/data/health.json", lambda route: route.fulfill(json=health))
    page.goto(static_site)
    page.get_by_text("System health", exact=True).click()
    playwright.expect(page.locator("#health-content")).to_contain_text("failed")
    playwright.expect(page.locator("#health-content")).to_contain_text("FIRMS unavailable")
    if has_last_good:
        playwright.expect(page.locator("#status")).to_have_text("Stale snapshot")
        playwright.expect(page.locator("#ranked button")).to_have_count(2)
    else:
        playwright.expect(page.locator("#summary")).to_have_text("No valid Live snapshot yet.")
