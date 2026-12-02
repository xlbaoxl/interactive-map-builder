from __future__ import annotations

import json
import wave
import zipfile
from pathlib import Path

import pytest

from mapcore.cli import main
from mapcore.map_builder import build_map

pytestmark = pytest.mark.browser
sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
ROOT = Path(__file__).resolve().parents[1]


def open_map(browser, html, viewport=(1280, 800), init=None, touch=False):
    context = browser.new_context(viewport={"width": viewport[0], "height": viewport[1]}, offline=True, has_touch=touch)
    if init:
        context.add_init_script(init)
    page = context.new_page()
    page.set_default_timeout(5000)
    page.goto(html.as_uri())
    page.wait_for_function("document.documentElement.dataset.imbReady === 'true'")
    return context, page


def toggle(page, module="review"):
    page.get_by_role("button", name="Map settings").click()
    page.locator("#imb-extension-" + module).click()


def save(page, text=None):
    if text is not None:
        page.locator("#imb-review-note").fill(text)
    page.locator("#imb-review-save").click()


def handoff(page):
    menu = page.locator(".imb-review-handoff")
    if menu.get_attribute("open") is None:
        menu.locator("summary").click()


def download(page, path):
    handoff(page)
    with page.expect_download() as request:
        page.locator("#imb-review-export").click()
    result = request.value
    assert result.suggested_filename == path.name
    result.save_as(path)
    if path.suffix == ".json":
        return json.loads(path.read_text(encoding="utf-8"))


def upload(page, path, confirm=None, operation="import"):
    handoff(page)
    if confirm is not None:
        page.once("dialog", lambda dialog: dialog.accept() if confirm else dialog.dismiss())
    with page.expect_file_chooser() as request:
        page.locator("#imb-review-" + operation).click()
    request.value.set_files(path)


def capture(page):
    return page.evaluate("window.__interactiveMapBuilderQA.actions.captureViewState()")


def assert_camera(page, expected):
    actual = capture(page)["map"]
    assert actual["zoom"] == expected["zoom"] and actual["basemap"] == expected["basemap"]
    assert page.evaluate("""([actual, expected]) => {
      const project = camera => L.CRS.EPSG3857.latLngToPoint(L.latLng(camera.center), camera.zoom);
      return project(actual).distanceTo(project(expected)) <= 2;
    }""", [actual, expected])


def csv_map(tmp_path):
    dist = tmp_path / "dist"
    assert main(["run", str(ROOT / "assets/examples/csv-points/places.csv"), "--crs", "EPSG:4326",
                 "--x", "longitude", "--y", "latitude", "--id-field", "place_id", "--label-field", "name",
                 "--search-fields", "name", "--filter-fields", "status", "--no-basemap", "--out", str(dist)]) == 0
    return dist / "map.html"


def test_csv_opinions_are_freeform_and_revisit_after_title_only_edit(tmp_path):
    path = csv_map(tmp_path)
    bundle = tmp_path / "review.json"
    safe_text = '<img src=x onerror="window.reviewExecuted=true">'
    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        ctx, page = open_map(browser, path)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        assert not page.locator("#imb-review-panel, #imb-overview-map").count()
        toggle(page)
        assert page.locator("#imb-review-status, #imb-review-new-object").count() == 0
        save(page, "这一片的建筑都有问题")
        save(page, "三角形的建筑不行，房子的建筑行")
        page.locator("#imb-review-link").click()
        page.locator("#imb-list [data-feature-id='P-001']").click()
        page.locator("#imb-review-draw").click()
        page.locator("#imb-review-draw-point").click()
        shield = page.locator(".imb-review-drawing")
        shield.click(position={"x": 60, "y": 120})
        page.locator("#imb-review-finish").click()
        assert page.evaluate("window.__interactiveMapBuilderQA.selectedId") == "P-001"
        save(page, safe_text)
        data = download(page, bundle)
        assert data["version"] == 2
        assert len(data["records"]) == 3
        assert [len(item["references"]) for item in data["records"]] == [0, 0, 1]
        item = data["records"][-1]
        assert item["references"][0]["feature_id"] == "P-001"
        assert item["annotations"][0]["type"] == "Point"
        assert item["view"]["state"]["map"] == capture(page)["map"]
        assert item["note"] == safe_text and not page.evaluate("window.reviewExecuted")
        snapshot = page.evaluate("window.__interactiveMapBuilderQA.actions.exportViewHTML()")
        assert item["id"] not in snapshot and "reviewExecuted=true" not in snapshot
        for _ in range(10):
            toggle(page)
            assert not page.locator("#imb-review-panel").count()
            toggle(page)
        assert page.locator("[data-review-id]").count() == 3
        toggle(page)
        page.locator("#imb-search").fill("no-record-in-fixture")
        page.wait_for_function("window.__interactiveMapBuilderQA.visibleRecordCount === 0")
        page.locator("#imb-search").fill("")
        page.wait_for_function("window.__interactiveMapBuilderQA.visibleRecordCount === 6")
        assert not errors
        ctx.close()

        assert main(["edit", "--dist", str(path.parent), "--title", "Revised points"]) == 0
        ctx, page = open_map(browser, path, (390, 844),
                             init="Object.defineProperty(window, 'localStorage', {get() { throw new Error('blocked'); }});")
        toggle(page)
        page.get_by_text("Local caching is unavailable.", exact=False).wait_for()
        upload(page, bundle)
        row = page.locator("[data-review-id]").first
        row.get_by_role("button", name="Revisit").click()
        assert_camera(page, item["view"]["state"]["map"])
        other = tmp_path / "roundtrip"
        other.mkdir()
        assert download(page, other / "review.json")["records"] == data["records"]
        assert page.title() == "Revised points"
        ctx.close()
        browser.close()


def overlap_spec(root, changed=False, missing=False):
    def feature(identifier, name, shape, points):
        return {"type": "Feature", "properties": {"id": identifier, "name": name},
                "geometry": {"type": shape, "coordinates": points}}

    def square(x, y, size):
        return [[[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]]

    buildings = [feature("shared", "Revised building" if changed else "North building",
                         "Polygon", square(120, 30, .001))]
    if missing:
        buildings = []
    layers = {
        "buildings": [*buildings, feature("south", "South building", "Polygon", square(120.002, 29.99, .003))],
        "roads": [feature("shared", "Crossing road", "LineString", [[119.99, 30.0005], [120.01, 30.0005]])],
        "points": [feature("station", "Station", "Point", [120.0005, 30.0005])],
    }
    for key, entries in layers.items():
        (root / f"{key}.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": entries}),
                                             encoding="utf-8")
    spec = {"schema_version": "1.2", "template": "multilayer", "title": "Overlapping objects", "basemaps": [],
            "layers": [{"id": name, "name": name, "source": {"path": f"{name}.geojson"}, "id_field": "id",
                        "label_field": "name", "search_fields": ["name"]} for name in layers]}
    path = root / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    return path


def click_map_coordinate(page, lat, lon):
    box = page.locator("#imb-map").bounding_box()
    delta = page.evaluate("""target => {
      const {center, zoom} = window.__interactiveMapBuilderQA.actions.captureViewState().map;
      const project = latlng => L.CRS.EPSG3857.latLngToPoint(L.latLng(latlng), zoom);
      return project(target).subtract(project(center));
    }""", [lat, lon])
    page.mouse.click(box["x"] + box["width"] / 2 + delta["x"], box["y"] + box["height"] / 2 + delta["y"])


def test_focused_polygon_hits_and_multi_object_opinion_with_independent_overview(tmp_path):
    original = tmp_path / "original"
    build_map(overlap_spec(tmp_path), original)
    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        ctx, page = open_map(browser, original / "map.html")
        page.locator("#imb-feature-type-select").select_option("buildings")
        click_map_coordinate(page, 30.0005, 120.0005)
        assert page.evaluate("window.__interactiveMapBuilderQA.selectedLinkId") == "buildings::shared"
        click_map_coordinate(page, 30.0005, 119.994)
        assert page.evaluate("window.__interactiveMapBuilderQA.selectedLinkId") == "roads::shared"
        page.locator("#imb-feature-type-select").select_option("buildings")
        north = page.locator('#imb-list [data-feature-id="buildings::shared"]')
        start = capture(page)["map"]
        north.click()
        assert capture(page)["map"] == start
        north.dblclick()
        assert capture(page)["map"]["zoom"] > start["zoom"]
        toggle(page, "overview")
        overview = page.locator("#imb-overview-canvas")
        overview.wait_for()
        other = overview.evaluate("node => node.toDataURL()")
        toggle(page)
        page.locator("#imb-review-link").click()
        click_map_coordinate(page, 30.0005, 120.0005)
        page.locator('#imb-list [data-feature-id="buildings::south"]').dblclick()
        page.wait_for_function("previous => document.querySelector('#imb-overview-canvas').toDataURL() !== previous", arg=other)
        page.locator("#imb-review-draw").click()
        page.locator("#imb-review-draw-polygon").click()
        shield = page.locator(".imb-review-drawing")
        for x, y in [(70, 115), (100, 140), (145, 120)]:
            shield.click(position={"x": x, "y": y})
        page.locator("#imb-review-undo").click()
        assert page.locator("#imb-review-finish").is_disabled()
        shield.click(position={"x": 145, "y": 120})
        page.locator("#imb-review-finish").click()
        save(page, "Check the space between these two buildings")
        data = download(page, tmp_path / "review.json")
        record = data["records"][0]
        assert len(data["records"]) == 1 and record["annotations"][0]["type"] == "Polygon"
        assert [(ref["layer_id"], ref["feature_id"]) for ref in record["references"]] == [
            ("buildings", "shared"), ("buildings", "south")]
        state = capture(page)["map"]
        toggle(page, "overview")
        assert capture(page)["map"] == state and overview.count() == 0
        assert page.locator(".imb-settings-trigger").evaluate("button => button.classList.contains('is-extension-active')")
        toggle(page, "overview")
        assert capture(page)["map"] == state
        ctx.close()
        browser.close()


def test_v1_import_retains_original_status_anchor_and_conservative_matches(tmp_path):
    original = tmp_path / "original"
    build_map(overlap_spec(tmp_path), original)
    file = tmp_path / "v1"
    file.mkdir()
    bundle = file / "review.json"
    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        ctx, page = open_map(browser, original / "map.html")
        toggle(page)
        page.locator("#imb-feature-type-select").select_option("buildings")
        page.locator("#imb-review-link").click()
        page.locator('#imb-list [data-feature-id="buildings::shared"]').click()
        save(page, "Original opinion")
        data = download(page, tmp_path / "review.json")
        item = data["records"][0]
        v1 = {key: item[key] for key in ("id", "note", "data_version", "created_at", "updated_at")}
        v1.update(target=item["references"][0], status="approved", geometry={"type": "Point", "coordinates": [120, 30]},
                  attachments=["old-ref.wav"])
        bundle.write_text(json.dumps({**data, "version": 1, "records": [v1]}), encoding="utf-8")
        ctx.close()

        for stage in ("changed", "deleted"):
            output = tmp_path / stage
            build_map(overlap_spec(tmp_path, changed=True, missing=stage == "deleted"), output)
            ctx, page = open_map(browser, output / "map.html")
            toggle(page)
            upload(page, bundle, confirm=False)
            page.get_by_text("Import cancelled.", exact=True).wait_for()
            assert page.locator("[data-review-id]").count() == 0
            upload(page, bundle, confirm=True)
            row = page.locator("[data-review-id]")
            row.get_by_text("Details", exact=True).click()
            assert row.locator("[data-match]").get_attribute("data-match") == ("recheck" if stage == "changed" else "unmatched")
            assert "Previous status: Approved." in row.inner_text()
            assert "no saved map view" in row.inner_text()
            migrated = download(page, output / "review.json")["records"][0]
            assert migrated["view"] is None and migrated["note"] == v1["note"]
            assert migrated["legacy"]["attachments"] == v1["attachments"]
            assert migrated["references"] == [v1["target"]] and migrated["annotations"] == [v1["geometry"]]
            assert migrated["created_at"] == v1["created_at"]
            invalid = output / "invalid.json"
            invalid.write_text(json.dumps({**data, "records": [
                {**migrated, "annotations": [{"type": "Point", "coordinates": [999, 30]}]}
            ]}), encoding="utf-8")
            upload(page, invalid)
            page.get_by_text("Could not import this opinion file.", exact=False).wait_for()
            assert row.count() == 1
            ctx.close()
        browser.close()


def test_audio_only_zip_roundtrip_and_permission_denial_fallback(tmp_path):
    html = csv_map(tmp_path)
    bundle = tmp_path / "review.zip"
    with sync_playwright() as driver:
        browser = driver.chromium.launch(args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
        ctx, page = open_map(browser, html)
        toggle(page)
        page.locator("#imb-review-record").click()
        page.get_by_role("button", name="Stop recording").wait_for()
        toggle(page)
        page.get_by_text("Stop recording and save the draft", exact=False).wait_for()
        page.locator(".leaflet-control-zoom-in").click()
        page.wait_for_timeout(1300)
        page.locator("#imb-review-mark-view").click()
        page.locator("#imb-review-record").click()
        page.get_by_role("button", name="Play recording").wait_for()
        save(page)
        page.get_by_role("button", name="Play recording").click()
        page.wait_for_function("document.querySelector('audio').currentTime > .05")
        download(page, bundle)
        with zipfile.ZipFile(bundle) as archive:
            assert archive.testzip() is None
            item = json.loads(archive.read("review.json"))["records"][0]
            audio = item["attachments"][0]
            assert item["note"] == "" and item["references"] == []
            assert audio["bytes"] == archive.getinfo("audio/" + audio["filename"]).file_size
            assert [step["seconds"] for step in audio["timeline"]][:1] == [0]
            assert len(audio["timeline"]) >= 2
        ctx.close()

        ctx, page = open_map(browser, html, init="""navigator.mediaDevices.getUserMedia = async () => {
          throw new DOMException("blocked for test", "NotAllowedError");
        };""")
        toggle(page)
        upload(page, bundle)
        row = page.locator("[data-review-id]")
        row.get_by_text("View timeline", exact=True).click()
        row.locator("ol button").first.click()
        assert_camera(page, audio["timeline"][0]["view"]["state"]["map"])
        row.get_by_role("button", name="Play recording").click()
        page.wait_for_function("document.querySelector('audio').currentTime > .05")
        page.locator("#imb-review-record").click()
        page.get_by_text("Microphone access was denied.", exact=False).wait_for()
        imported = tmp_path / "input.wav"
        with wave.open(str(imported), "wb") as source:
            source.setparams((1, 2, 8000, 8000, "NONE", "not compressed"))
            source.writeframes(b"\0\0" * 8000)
        upload(page, imported, operation="import-audio")
        page.locator(".imb-review-audio-draft").get_by_role("button", name="Play recording").wait_for()
        save(page)
        assert row.count() == 2
        ctx.close()
        browser.close()
