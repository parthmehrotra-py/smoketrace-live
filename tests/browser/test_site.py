"""The v2 page in Chromium. Data and map hosts are routed, so no test uses the network."""

import copy
import hashlib
import json
import re
import struct
import zlib
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from shutil import copytree, ignore_patterns
from threading import Thread

import pytest

from scripts.pages_release import package

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect

ROOT = Path(__file__).resolve().parents[2]
TILES = "https://tiles.openfreemap.org/"
TERRAIN = "https://s3.amazonaws.com/elevation-tiles-prod/"
LATEST = "https://raw.githubusercontent.com/parthmehrotra-py/smoketrace-live/latest-data/latest.json"
AGREE = "Air reaching Delhi passed near fires in Hisar, Jind and Karnal"
BANNED = re.compile(r"caused|source of the smoke|probability|confidence|\u2014", re.IGNORECASE)


def _png(size=256):
    """A flat terrarium tile at sea level."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    rows = (b"\x00" + b"\x80\x00\x00" * size) * size
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class QuietHandler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript"}

    def log_message(self, format, *args):
        pass


@pytest.fixture(scope="module")
def static_site(tmp_path_factory):
    """The packaged page without any season data, served from a nested path."""
    source = copytree(ROOT / "site", tmp_path_factory.mktemp("source") / "site", ignore=ignore_patterns("v2"))
    root = tmp_path_factory.mktemp("pages")
    package(source, root / "nested/smoketrace")
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=root)) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/nested/smoketrace/"
        finally:
            server.shutdown()
            thread.join()


def _group(district, country, models, share, sensitive=False, detections=1, supported=1):
    return {"district": district, "country": country, "share": share, "detection_count": detections,
            "supported_count": supported, "models_agreeing": models, "top_fire_share": 1.0,
            "sensitive": sensitive}


def _fire(district, models, lag, frp, lat, lon, country="IND"):
    return {"id": f"{district}-{lag}-{frp}", "lat": lat, "lon": lon, "frp_mw": frp,
            "acquired_at": "2026-11-07T08:00:00Z", "district": district, "country": country, "share": 0.25,
            "models_passing": models, "supported": len(models) >= 2, "closest_km": 12.5 if models else None,
            "closest_lag_h": lag if models else None}


def snapshot(date="2026-11-08", mode="archive", **changes):
    """A small hand-written file in the schema 2 shape."""
    models = ["era5", "gfs", "icon"]
    data = {
        "schema_version": 2, "model_version": "trajectory-ensemble-2", "mode": mode,
        "dataset_kind": "observations", "target_at": f"{date}T09:00:00Z", "generated_at": f"{date}T12:00:00Z",
        "status": "agree", "summary": {"detections": 6, "supported": 4, "near_paths": 5, "areas": 5},
        "wind_models": models, "wind_failures": {}, "mixing_height_filled": ["icon"],
        "fire_product": "VIIRS_NOAA20_NRT", "unlocated": None, "settings": {"area_model_share": 0.05},
        "areas": [
            _group("Hisar", "IND", models, 0.4, True, 2, 2),
            _group("Jind", "IND", ["era5", "icon"], 0.3),
            _group("Karnal", "IND", ["gfs", "icon"], 0.2),
            _group("Rohtak", "IND", ["era5"], 0.004, supported=0),
            _group("Okara", "PAK", [], 0.0, supported=0),
        ],
        "fires": [
            _fire("Hisar", models, 30.0, 8.5, 29.2, 75.7),
            _fire("Hisar", ["era5", "gfs"], 11.0, 2.0, 29.1, 75.8),
            _fire("Jind", ["era5", "icon"], 20.0, 5.0, 29.3, 76.3),
            _fire("Karnal", ["gfs", "icon"], 14.0, 3.0, 29.7, 76.9),
            _fire("Rohtak", ["era5"], 9.0, 1.0, 28.9, 76.6),
            _fire("Okara", [], None, 1.0, 30.8, 73.6, "PAK"),
        ],
        "paths": [
            {"model": model, "central": True,
             "points": [[28.6139 + h * 0.03, 77.209 - h * (0.03 + i * 0.005)] for h in range(49)]}
            for i, model in enumerate(models)
        ],
        "wind_field": {
            "times": [f"2026-11-{6 + (9 + 3 * i) // 24:02d}T{(9 + 3 * i) % 24:02d}:00:00Z" for i in range(17)],
            "lats": list(range(26, 35)), "lons": list(range(72, 81)),
            "u": [[3.0] * 81] * 17, "v": [[-2.0] * 81] * 17,
        },
    }
    data.update(copy.deepcopy(changes))
    return data


def with_heat(data):
    """The shape after the heat source screen, with one source outside the districts."""
    data.update(model_version="a-later-model", heat_source_check={
        "radius_km": 0.4, "min_dates": 5, "min_span_days": 21, "period_start": "2025-10-01",
        "period_end": "2026-09-30", "product": "VIIRS_NOAA20_SP", "reference_count": 100, "points_sha256": "0" * 64,
    }, heat_sources=[
        {"id": "kiln", "acquired_at": "2026-11-07T20:00:00Z", "lat": 29.9, "lon": 75.2, "frp_mw": 1.5,
         "district": "Hisar", "country": "IND"},
        {"id": "works", "acquired_at": "2026-11-07T08:00:00Z", "lat": 30.4, "lon": 74.6, "frp_mw": 2.0,
         "district": None, "country": None},
    ])
    data["summary"]["heat_sources"] = 2
    return data


def _entry(data, content):
    date = data["target_at"][:10]
    return {"date": date, "file": f"{date}.json", "status": data["status"],
            "supported": data["summary"]["supported"], "target_at": data["target_at"],
            "complete": not data["wind_failures"], "sha256": hashlib.sha256(content).hexdigest()}


class Site:
    """Serves one routed season and records anything the page should not have done."""

    def __init__(self, context, base):
        self.base, self.days, self.index, self.latest = base, {}, {}, None
        self.unexpected, self.errors = [], []
        context.route("**/*", self._local)
        context.route(TILES + "**", self._tiles)
        context.route(TERRAIN + "**", lambda route: route.fulfill(content_type="image/png", body=_png()))
        context.route("**/data/v2/**", self._data)
        context.route(LATEST, self._latest)
        context.add_init_script(
            "addEventListener('securitypolicyviolation', e => console.error('CSP ' + e.violatedDirective))")
        self.season([snapshot()])

    def season(self, days, default=None, failed=()):
        self.days = {d["target_at"][:10]: json.dumps(d).encode() for d in days}
        entries = [_entry(d, self.days[d["target_at"][:10]]) for d in days]
        entries += [{"date": date, "status": "failed", "error": "window_not_available"} for date in failed]
        self.index = {"schema_version": 2, "default_date": default or entries[0]["date"],
                      "days": sorted(entries, key=lambda e: e["date"])}

    def watch(self, page):
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)

    def open(self, page, hash=""):
        page.goto(self.base + hash)

    def _local(self, route):
        if route.request.url.startswith(self.base):
            route.continue_()
        else:
            self.unexpected.append(route.request.url)
            route.abort()

    def _tiles(self, route):
        if route.request.url == TILES + "planet":
            route.fulfill(json={"tilejson": "3.0.0", "tiles": [TILES + "t/{z}/{x}/{y}.pbf"], "maxzoom": 14,
                                "attribution": "OpenFreeMap OpenMapTiles OpenStreetMap"},
                          headers={"Access-Control-Allow-Origin": "*"})
        else:
            route.fulfill(body=b"", headers={"Access-Control-Allow-Origin": "*"})

    def _latest(self, route):
        headers = {"Access-Control-Allow-Origin": "*"}
        if self.latest:
            route.fulfill(json=self.latest, headers=headers)
        else:
            route.fulfill(status=404, body="", headers=headers)

    def _data(self, route):
        name = route.request.url.split("/")[-1]
        if name == "index.json":
            route.fulfill(json=self.index)
        elif name[:-5] in self.days:
            route.fulfill(body=self.days[name[:-5]], content_type="application/json")
        else:
            route.fulfill(status=404, body="")


@pytest.fixture
def site(context, page, static_site):
    served = Site(context, static_site)
    served.watch(page)
    yield served
    assert not served.unexpected
    assert not served.errors


def _drawn(page, hours="24"):
    expect(page.locator("#map")).to_have_attribute("data-drawn", hours, timeout=20000)


def _title(page, text):
    expect(page.locator("#title")).to_have_text(text)


def _area(page, name):
    return page.get_by_role("button", name=re.compile(f"^{name}"))


def test_default_day_and_its_words(page, site):
    other = snapshot("2026-11-07")
    site.season([other, snapshot()], default="2026-11-08", failed=["2026-10-01", "2026-10-02"])
    site.open(page)
    default = site.index["default_date"]
    _title(page, AGREE)
    expect(page.locator("#date")).to_have_value(default)
    expect(page.locator("#lede")).to_have_text(
        "4 of 6 fire detections in the 48 hours before 14:30 IST on 8 November 2026 were supported by at least "
        "two weather models. Models used: ERA5, GFS and ICON.")
    expect(page.locator("#fragile")).to_have_text("Hisar depends on a single detection for its place in the list.")
    expect(page.locator(".dates")).to_contain_text("Opens on the season day with the most supported detections")
    expect(page.locator("#missing")).to_contain_text(
        "1 and 2 October 2026 are not available: no single FIRMS product covers the 48 hours before them.")
    expect(page.locator("#spread")).to_be_hidden()
    expect(page.locator("#list-rule")).to_contain_text("at least 5% of a model's influence to count for that model")
    expect(page.locator("#areas > li")).to_have_count(3)
    expect(_area(page, "Hisar")).to_contain_text("3 of 3 models")
    expect(_area(page, "Hisar")).to_contain_text("40%")
    page.get_by_text("Other areas a path passed").click()
    expect(_area(page, "Rohtak")).to_contain_text("0 supported")
    expect(_area(page, "Rohtak")).to_contain_text("<1%")
    expect(page.locator("#unpassed")).to_have_text("No path passed the 1 detection in 1 other district.")
    expect(page.locator("#results")).to_contain_text("It does not measure how much smoke reached Delhi.")
    page.get_by_text("About this data").click()
    expect(page.locator("#facts")).to_contain_text("ICON has no mixing height")
    _drawn(page)
    expect(page.locator(".maplibregl-ctrl-attrib")).to_contain_text("Terrain Tiles")
    expect(page.locator(".maplibregl-ctrl-attrib")).to_contain_text("OpenStreetMap")
    assert not BANNED.search(page.locator("body").inner_text())
    page.get_by_role("link", name="How it works").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("How it works")
    expect(page.locator("#method")).to_contain_text("Debdut Pal, Data & Modeling lead")
    # The one permitted use of "caused" says what a correlation does not show.
    text = page.locator("body").inner_text().replace("does not show that smoke caused a reading", "")
    assert not BANNED.search(text)
    assert page.request.get(site.base + "data/research.json").ok


def test_repeated_heat_sources_are_shown_apart(page, site):
    site.season([with_heat(snapshot()), snapshot("2026-11-07")], default="2026-11-08")
    site.open(page)
    _drawn(page)
    expect(page.locator("#heat-line")).to_have_text(
        "2 detections left out as repeated heat sources, such as kilns or factories.")
    expect(page.locator("#key-heat")).to_have_text("Repeated heat source, left out")
    expect(page.locator("#lede")).to_contain_text("of 6 fire detections")
    page.get_by_text("Detections left out", exact=True).click()
    expect(page.locator("#heat-list li")).to_have_text(
        ["Hisar, 8 Nov, 01:30 IST, 1.5 MW", "Outside mapped districts, 7 Nov, 13:30 IST, 2 MW"])
    marked = page.evaluate("document.querySelector('#air').toDataURL()")
    page.get_by_label("Date").select_option("2026-11-07")
    _title(page, AGREE)
    expect(page.locator("#lede")).to_contain_text("7 November")
    expect(page.locator("#heat")).to_be_hidden()
    expect(page.locator("#key-heat")).to_be_hidden()
    assert page.evaluate("document.querySelector('#air').toDataURL()") != marked
    page.get_by_role("link", name="How it works").click()
    expect(page.locator("#heat-rule")).to_contain_text(
        "within 0.4 km on at least 5 dates spanning at least 21 days")
    expect(page.locator("#heat-method")).to_contain_text("No site was individually confirmed")
    expect(page.locator("#heat-method")).to_contain_text("It found 234 of the 251 labelled detections (93%)")
    expect(page.locator("#heat-method blockquote")).to_have_count(0)
    assert not BANNED.search(page.locator("body").inner_text().replace("smoke caused a reading", ""))


def test_files_without_the_heat_screen_say_nothing_about_it(page, site):
    site.open(page)
    _title(page, AGREE)
    expect(page.locator("#heat")).to_be_hidden()
    expect(page.locator("#key-heat")).to_be_hidden()
    with page.expect_response("**/2026-11-08.json"):
        page.get_by_role("link", name="How it works").click()
    expect(page.locator("#method")).to_be_visible()
    expect(page.locator("#heat-method")).to_be_hidden()


def test_date_choice_skips_failed_days_and_follows_history(page, site):
    site.season([snapshot("2026-11-01"), snapshot("2026-11-03", status="disagree")],
                default="2026-11-01", failed=["2026-11-02"])
    site.open(page)
    expect(page.locator("#date")).to_have_value("2026-11-01")
    expect(page.locator("#date option")).to_have_text(
        ["1 November, 4 supported fires", "3 November, 4 supported fires"])
    expect(page.get_by_role("button", name="Previous day")).to_be_disabled()
    page.get_by_role("button", name="Next day").click()
    expect(page.locator("#date")).to_have_value("2026-11-03")
    _title(page, "The weather models disagree on which fires Delhi's air passed")
    expect(page.get_by_role("button", name="Next day")).to_be_disabled()
    page.get_by_label("Date").select_option("2026-11-01")
    _title(page, AGREE)
    page.go_back()
    expect(page.locator("#date")).to_have_value("2026-11-03")
    page.go_forward()
    expect(page.locator("#date")).to_have_value("2026-11-01")
    # The strip is a pointer shortcut: three calendar days, the last one built.
    expect(page.locator("#strip rect")).to_have_count(3)
    box = page.locator("#strip").bounding_box()
    page.mouse.click(box["x"] + box["width"] * 0.9, box["y"] + 20)
    expect(page.locator("#date")).to_have_value("2026-11-03")


@pytest.mark.parametrize(("hash", "title"), [
    ("#day/2026-11-05", "5 November 2026 is not available"),
    ("#day/2026-10-01", "1 October 2026 is not available"),
    ("#day/nonsense", "This date is not available"),
])
def test_unbuilt_and_failed_dates_offer_the_default(page, site, hash, title):
    site.season([snapshot()], failed=["2026-10-01"])
    site.open(page, hash)
    _title(page, title)
    expect(page.locator("#slider")).to_be_disabled()
    page.get_by_role("link", name="Open 8 November 2026").click()
    _title(page, AGREE)


@pytest.mark.parametrize("damage", ["server error", "other bytes", "fixture data", "wrong date", "bad shape"])
def test_a_bad_day_file_is_not_shown(page, context, site, damage):
    data = snapshot()
    if damage == "fixture data":
        data["dataset_kind"] = "fixture"
    if damage == "bad shape":
        del data["wind_field"]["u"]
    site.season([data])
    if damage == "other bytes":
        site.days["2026-11-08"] += b" "
    if damage == "wrong date":
        content = json.dumps(snapshot("2026-11-07")).encode()
        site.days["2026-11-08"] = content
        site.index["days"][0]["sha256"] = hashlib.sha256(content).hexdigest()
    if damage == "server error":
        context.route("**/data/v2/2026-11-08.json", lambda route: route.fulfill(status=500, body=""))
    site.open(page)
    _title(page, "8 November 2026 could not be read")
    expect(page.locator("#results")).to_be_hidden()
    if damage == "server error":
        assert all("500" in error for error in site.errors)
        site.errors.clear()


def test_latest_missing_leaves_the_season_alone(page, site):
    site.open(page, "#latest")
    _title(page, "Latest is not available yet")
    page.get_by_role("link", name="See the season").click()
    _title(page, AGREE)
    expect(page.locator("#age")).to_be_hidden()
    assert all("404" in error for error in site.errors)
    site.errors.clear()


@pytest.mark.parametrize(("hour", "age"), [
    (12, "Data for 8 Nov, 14:30 IST, 3 hours old."),
    (16, "Stale data. Data for 8 Nov, 14:30 IST, 7 hours old."),
])
def test_latest_shows_its_age(page, site, hour, age):
    site.latest = snapshot(mode="latest")
    page.clock.set_fixed_time(datetime(2026, 11, 8, hour, tzinfo=timezone.utc))
    site.open(page, "#latest")
    _title(page, AGREE)
    expect(page.locator("#age")).to_have_text(age)
    expect(page.locator("#date")).to_be_hidden()
    expect(page.get_by_role("link", name="Latest")).to_have_attribute("aria-current", "page")


@pytest.mark.parametrize(("status", "title"), [
    ("disagree", "The weather models disagree on which fires Delhi's air passed"),
    ("none_near", "No detected fires near the paths inside the area searched"),
])
def test_findings_without_agreement(page, site, status, title):
    models = [] if status == "none_near" else ["era5"]
    site.season([snapshot(
        status=status, summary={"detections": 1, "supported": 0, "near_paths": len(models), "areas": 1},
        areas=[_group("Hisar", "IND", models, 1.0, supported=0)],
        fires=[_fire("Hisar", models, 20.0, 2.0, 29.2, 75.7)])])
    site.open(page)
    _title(page, title)
    expect(page.locator("#agreed")).to_be_hidden()
    expect(page.locator("#others")).to_be_visible(visible=status == "disagree")
    expect(page.locator("#lede")).to_contain_text("0 of 1 fire detection in")
    none = status == "none_near"
    expect(page.locator("#order-rule")).to_be_visible(visible=not none)
    expect(page.locator("#none-passed")).to_be_visible(visible=none)
    if none:
        expect(page.locator("#none-passed")).to_have_text("Detections no path passed: 1.")


@pytest.mark.parametrize(("listed", "status", "sentence"), [
    (2, "agree", "Supported fires lie in 4 districts. The 2 listed below are the areas at least two models agree on, "
                 "and hold 40% of the modelled influence."),
    (1, "agree", "Supported fires lie in 4 districts. The 1 listed below is the area at least two models agree on, "
                 "and holds 30% of the modelled influence."),
    (0, "disagree", "Supported fires lie in 4 districts. None is an area at least two models agree on."),
])
def test_districts_with_supported_fires_outside_the_list_are_explained(page, site, listed, status, sentence):
    # One district name occurs in both countries, so it counts twice.
    places = [("Hisar", "IND", 0.3), ("Jind", "IND", 0.1), ("Kasur", "IND", 0.05), ("Kasur", "PAK", 0.04)]
    areas = [_group(name, country, ["era5", "gfs"] if i < listed else ["era5"], share, supported=2)
             for i, (name, country, share) in enumerate(places)]
    site.season([snapshot(status=status, areas=areas, settings={"area_model_share": 0.1}, fires=[
        _fire(name, ["era5", "gfs"], 20.0, 2.0, 29.2, 75.7, country) for name, country, _ in places])])
    site.open(page)
    expect(page.locator("#spread")).to_have_text(sentence)
    expect(page.locator("#count-rule")).to_contain_text("at least 10% of that model's influence")
    page.get_by_text("Other areas a path passed").click()
    expect(_area(page, re.escape("Kasur (Pakistan)"))).to_contain_text("2 supported")


def test_legend_dominant_detection_and_no_season_warning_on_latest(page, site):
    areas = [_group("Hisar", "IND", ["era5", "gfs"], 0.6, detections=2),
             _group("Jind", "IND", ["era5", "gfs"], 0.4)]
    areas[0]["top_fire_share"] = 0.87
    site.season([snapshot(areas=areas)])
    site.index["days"][0]["last_failure"] = {"code": "http_503"}
    site.latest = snapshot(mode="latest")
    site.open(page)
    expect(page.locator(".key")).to_contain_text("Fire passed by two or more models")
    expect(page.locator(".key")).to_contain_text("Other fires, passed by one model or none")
    _area(page, "Hisar").click()
    expect(page.locator(".panel")).to_contain_text("One detection holds 87% of this area's influence.")
    _area(page, "Jind").click()
    expect(page.locator(".panel")).not_to_contain_text("One detection holds")
    page.get_by_text("About this data").click()
    expect(page.locator("#facts")).to_contain_text("A later rebuild of this day failed")
    page.get_by_role("link", name="Latest").click()
    expect(page.locator("#age")).to_be_visible()
    expect(page.locator("#facts")).not_to_contain_text("A later rebuild")


def _background(page):
    return page.evaluate("getComputedStyle(document.body).backgroundColor")


LIGHT, DARK = "rgb(255, 255, 255)", "rgb(22, 28, 32)"


def test_theme_follows_the_system_until_chosen(page, site):
    page.emulate_media(color_scheme="dark")
    site.open(page)
    _title(page, AGREE)
    assert _background(page) == DARK
    expect(page.locator("#theme")).to_have_text("Light theme")
    page.emulate_media(color_scheme="light")
    expect(page.locator("#theme")).to_have_text("Dark theme")
    assert _background(page) == LIGHT


def test_chosen_theme_persists_and_is_set_before_the_first_paint(page, context, site):
    page.emulate_media(color_scheme="light")
    site.open(page)
    page.get_by_role("button", name="Dark theme").click()
    assert _background(page) == DARK
    expect(page.get_by_role("button", name="Light theme")).to_be_focused()
    context.add_init_script(
        "requestAnimationFrame(() => { window.firstTheme = document.documentElement.dataset.theme || 'none'; })")

    def slow(route):
        page.wait_for_timeout(400)
        route.continue_()

    context.route("**/smoketrace/app.js", slow)
    page.reload()
    _title(page, AGREE)
    assert page.evaluate("window.firstTheme") == "dark"
    assert _background(page) == DARK
    page.get_by_role("button", name="Light theme").click()
    page.reload()
    assert _background(page) == LIGHT


def test_theme_works_when_storage_is_blocked(page, site):
    page.add_init_script("""Object.defineProperty(window, 'localStorage',
        { get() { throw new DOMException('blocked', 'SecurityError'); } });""")
    page.emulate_media(color_scheme="light")
    site.open(page)
    _title(page, AGREE)
    page.get_by_role("button", name="Dark theme").click()
    assert _background(page) == DARK
    page.get_by_role("button", name="Light theme").click()
    assert _background(page) == LIGHT


def test_switching_theme_keeps_the_view_and_fetches_no_data(page, site):
    page.emulate_media(color_scheme="light", reduced_motion="reduce")
    site.season([snapshot(), snapshot("2026-11-07")], default="2026-11-07")
    site.open(page, "#day/2026-11-08")
    _drawn(page)
    _area(page, "Hisar").click()
    page.locator("#slider").focus()
    page.keyboard.press("ArrowRight")
    page.locator(".maplibregl-canvas").first.focus()
    page.keyboard.press("ArrowLeft")
    page.wait_for_timeout(800)
    paths = "document.querySelector('#air').toDataURL()"
    before = page.evaluate(paths)
    fetched = []
    page.on("request", lambda r: fetched.append(r.url) if "/data/" in r.url else None)
    page.get_by_role("button", name="Dark theme").click()
    assert page.evaluate(paths) != before
    expect(page.locator("#date")).to_have_value("2026-11-08")
    expect(page.locator("#slider")).to_have_value("-29")
    expect(_area(page, "Hisar")).to_have_attribute("aria-expanded", "true")
    page.get_by_role("button", name="Light theme").click()
    # The same pixels again: the map position, hour and selection did not move.
    assert page.evaluate(paths) == before
    assert not fetched


def test_dark_theme_text_contrast(page, site):
    page.emulate_media(color_scheme="dark")
    site.open(page)
    _title(page, AGREE)
    low = page.evaluate(r"""(selectors) => {
        const rgb = c => c.match(/[\d.]+/g).slice(0, 4).map(Number);
        const light = c => { const [r, g, b] = rgb(c).slice(0, 3).map(v => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
            return .2126 * r + .7152 * g + .0722 * b; };
        const behind = e => { for (; e; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor;
            if ((rgb(c)[3] ?? 1) > 0) return c; } };
        return selectors.map(s => { const e = document.querySelector(s);
            const [a, b] = [light(getComputedStyle(e).color), light(behind(e))].sort((x, y) => y - x);
            return [s, (a + .05) / (b + .05)]; }).filter(([, ratio]) => ratio < 4.5);
    }""", ["#title", "#lede", "#list-rule", "nav a:not([aria-current])", "nav a[aria-current]", "#theme", "#play",
           "#date", "#areas b", "#areas span", "#areas .share", ".ticks span", ".key li"])
    assert low == []
    # A hidden map has no size. Drawing it must not fail.
    page.get_by_role("link", name="How it works").click()
    expect(page.locator("#method")).to_be_visible()
    page.wait_for_timeout(300)


def test_the_pm25_check_table_fits_a_phone(page, site):
    page.set_viewport_size({"width": 375, "height": 740})
    site.open(page, "#method")
    section = page.locator("#pm-check")
    expect(section.get_by_role("heading")).to_have_text("Check against measured PM2.5")
    expect(section.get_by_role("row", name="Total fire power")).to_contain_text("[\u22120.20, 0.81]")
    box = section.locator("table").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 375
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_a_missing_model_is_named(page, site):
    site.season([snapshot(wind_models=["gfs", "icon"], wind_failures={"ecmwf": "http_503"},
                          areas=[_group("Hisar", "IND", ["gfs", "icon"], 1.0)],
                          fires=[_fire("Hisar", ["gfs", "icon"], 20.0, 2.0, 29.2, 75.7)])])
    site.open(page)
    expect(page.locator("#lede")).to_contain_text("Models used: GFS and ICON. Missing: ECMWF.")
    expect(_area(page, "Hisar")).to_contain_text("2 of 2 models")


def test_an_older_response_never_replaces_a_newer_one(page, context, site):
    second = snapshot("2026-11-07", status="disagree")
    site.season([snapshot(), second], default="2026-11-07")
    held = []
    context.route("**/data/v2/2026-11-08.json", lambda route: held.append(route))
    site.open(page)
    expect(page.locator("#date")).to_have_value("2026-11-07")
    page.get_by_label("Date").select_option("2026-11-08")
    _title(page, "Loading 8 November 2026")
    page.wait_for_timeout(200)
    assert len(held) == 1
    page.get_by_label("Date").select_option("2026-11-07")
    disagree = "The weather models disagree on which fires Delhi's air passed"
    _title(page, disagree)
    with page.expect_response("**/2026-11-08.json"):
        held[0].fulfill(body=site.days["2026-11-08"], content_type="application/json")
    page.wait_for_timeout(300)
    _title(page, disagree)


def test_file_text_stays_text(page, site):
    name = '<img src=x onerror="window.injected=1">'
    site.season([snapshot(areas=[_group(name, "IND", ["era5", "gfs"], 1.0, True)],
                          fires=[_fire(name, ["era5", "gfs"], 20.0, 2.0, 29.2, 75.7)])])
    site.open(page)
    _title(page, f"Air reaching Delhi passed near fires in {name}")
    page.locator("#areas button").click()
    expect(page.locator(".panel li")).to_have_count(1)
    assert page.evaluate("window.injected") is None
    assert page.locator(".body img").count() == 0


def test_area_and_slider_by_keyboard(page, site):
    site.open(page)
    _drawn(page)
    hisar, jind = _area(page, "Hisar"), _area(page, "Jind")
    hisar.focus()
    page.keyboard.press("Enter")
    expect(hisar).to_have_attribute("aria-expanded", "true")
    # The strongest supported fire is 30 h before arrival.
    expect(page.locator("#slider")).to_have_value("-30")
    expect(page.locator(".panel p").first).to_have_text(
        "2 detections here in the 48 hours, 2 supported by at least two weather models.")
    expect(page.locator(".panel li").first).to_have_text(
        "7 Nov, 13:30 IST, 8.5 MW, closest approach 12.5 km, ERA5, GFS and ICON")
    _drawn(page, "30")
    jind.focus()
    page.keyboard.press("Space")
    expect(page.locator("#slider")).to_have_value("-20")
    expect(hisar).to_have_attribute("aria-expanded", "false")
    expect(page.locator(".panel")).to_have_count(1)
    page.keyboard.press("Enter")
    expect(page.locator(".panel")).to_have_count(0)

    paths = "document.querySelector('#air').toDataURL()"
    before = page.evaluate(paths)
    slider = page.locator("#slider")
    slider.focus()
    page.keyboard.press("ArrowRight")
    expect(slider).to_have_attribute("aria-valuetext", "Sat 7 Nov, 19:30 IST, 19 h before arrival")
    page.keyboard.press("End")
    expect(slider).to_have_attribute("aria-valuetext", "Sun 8 Nov, 14:30 IST, Arrival in Delhi")
    page.keyboard.press("Home")
    expect(page.locator("#ago")).to_have_text("48 h before arrival")
    _drawn(page, "48")
    assert page.evaluate(paths) != before


def _lines(page):
    return page.evaluate("document.querySelector('#wind').toDataURL()")


def test_wind_moves_then_stops(page, site):
    site.open(page)
    _drawn(page)
    first = _lines(page)
    page.wait_for_timeout(300)
    assert _lines(page) != first
    page.wait_for_timeout(4800)
    still = _lines(page)
    page.wait_for_timeout(300)
    assert _lines(page) == still


def test_reduced_motion_draws_still_lines_and_play_still_steps(page, site):
    page.emulate_media(reduced_motion="reduce")
    site.open(page)
    _drawn(page)
    blank = page.evaluate("""() => { const c = document.querySelector('#wind'), e = document.createElement('canvas');
        e.width = c.width; e.height = c.height; return e.toDataURL(); }""")
    first = _lines(page)
    assert first != blank
    page.wait_for_timeout(300)
    assert _lines(page) == first
    page.get_by_role("button", name="Play").click()
    expect(page.locator("#slider")).not_to_have_value("-24")
    page.get_by_role("button", name="Pause").click()
    expect(page.get_by_role("button", name="Play")).to_be_visible()


def _still_usable(page):
    _title(page, AGREE)
    page.locator("#slider").focus()
    page.keyboard.press("ArrowLeft")
    expect(page.locator("#ago")).to_have_text("25 h before arrival")
    _area(page, "Jind").click()
    expect(page.locator(".panel li")).to_have_count(1)


def test_blocked_tiles(page, context, site):
    context.route(TILES + "**", lambda route: route.abort())
    context.route(TERRAIN + "**", lambda route: route.abort())
    site.open(page)
    expect(page.locator("#map-note")).to_contain_text("Some of the background map could not load")
    _still_usable(page)
    assert all("Failed to load" in e or "Failed to fetch" in e for e in site.errors), site.errors
    site.errors.clear()


def test_webgl_unavailable(page, site):
    page.add_init_script("""const real = HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext = function (kind, ...rest) {
            return kind.startsWith('webgl') ? null : real.call(this, kind, ...rest); };""")
    site.open(page)
    expect(page.locator("#map-note")).to_contain_text("The map could not start in this browser")
    _still_usable(page)
    site.errors.clear()  # MapLibre may log its own start-up failure.


@pytest.mark.parametrize(("width", "height"), [(375, 740), (768, 1024), (1440, 900)])
def test_layout_has_no_sideways_scroll_and_large_targets(page, site, width, height):
    page.set_viewport_size({"width": width, "height": height})
    site.open(page)
    _title(page, AGREE)
    _drawn(page)
    fits = "document.documentElement.scrollWidth <= innerWidth"
    assert page.evaluate(fits)
    expect(page.locator("h1:visible")).to_have_count(1)
    date = page.locator("#date").bounding_box()
    assert date["y"] + date["height"] <= height
    small = page.evaluate("""[...document.querySelectorAll('button, select, summary, nav a, .brand, input')]
        .filter(e => e.offsetParent && e.getBoundingClientRect().height < 44 || e.offsetParent && e.getBoundingClientRect().width < 44)
        .map(e => e.outerHTML.slice(0, 80))""")
    assert not small
    if width < 861:
        order = [page.locator(s).bounding_box()["y"] for s in ("#map", "#slider", "#title", "#areas")]
        assert order == sorted(order)
        expect(page.locator("#strip")).to_be_hidden()
    else:
        expect(page.locator("#strip")).to_be_visible()
    _area(page, "Hisar").click()
    assert page.evaluate(fits)
    page.get_by_role("link", name="How it works").click()
    expect(page.locator("#method")).to_be_visible()
    assert page.evaluate(fits)


def test_the_built_season_day_from_the_repository(page, site):
    content = (ROOT / "site/data/v2/2026-11-08.json").read_bytes()
    data = json.loads(content)
    site.days = {"2026-11-08": content}
    site.index = {"schema_version": 2, "default_date": "2026-11-08", "days": [_entry(data, content)]}
    site.open(page)
    named = [a["district"] for a in data["areas"] if len(a["models_agreeing"]) >= 2][:3]
    _title(page, f"Air reaching Delhi passed near fires in {', '.join(named[:-1])} and {named[-1]}")
    expect(page.locator("#areas > li b")).to_have_text(
        [a["district"] for a in data["areas"] if len(a["models_agreeing"]) >= 2])
    expect(page.locator("#lede")).to_contain_text(f"{data['summary']['supported']} of")
    _drawn(page)
    page.locator("#areas button").first.click()
    expect(page.locator(".panel li")).to_have_count(data["areas"][0]["supported_count"])


def test_path_time_outside_the_fire_area_is_noted(page, site):
    """11 October has a note. 16 November, under a tenth outside, has none. Both are repository files."""
    content = {date: (ROOT / f"site/data/v2/{date}.json").read_bytes() for date in ("2026-10-11", "2026-11-16")}
    site.days = content
    site.index = {"schema_version": 2, "default_date": "2026-10-11",
                  "days": [_entry(json.loads(body), body) for body in content.values()]}
    site.open(page)
    _title(page, "No detected fires near the paths inside the area searched")
    note = page.locator("#outside")
    expect(note).to_have_text(
        "Fires were searched only between 73.5-79\u00b0E and 27-33\u00b0N. 74% of the modelled path time fell "
        "outside that area, so fires there would be missed.")
    page.get_by_label("Date").select_option("2026-11-16")
    expect(page.locator("#lede")).to_contain_text("16 November")
    expect(note).to_be_hidden()
    page.get_by_label("Date").select_option("2026-10-11")
    expect(note).to_be_visible()
