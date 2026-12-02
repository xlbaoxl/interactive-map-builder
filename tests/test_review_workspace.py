from __future__ import annotations

import json
from pathlib import Path

import pytest

from mapcore.cli import main
from mapcore.map_builder import build_map

pytestmark = pytest.mark.browser
sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
ROOT = Path(__file__).resolve().parents[1]


def open_map(browser, html, viewport=(1280, 800), block_storage=False):
    context = browser.new_context(viewport={"width": viewport[0], "height": viewport[1]}, offline=True)
    if block_storage:
        context.add_init_script("Object.defineProperty(window, 'localStorage', {get() { throw new Error('blocked'); }});")
    page = context.new_page()
    page.set_default_timeout(5000)
    page.goto(html.as_uri())
    page.wait_for_function("document.documentElement.dataset.imbReady === 'true'")
    return context, page


def toggle(page):
    page.get_by_role("button", name="Map settings").click()
    page.locator("#imb-extension-review").click()


def save(page, text, status="approved"):
    page.locator("#imb-review-note").fill(text)
    page.locator("#imb-review-status").select_option(status)
    page.locator("#imb-review-save").click()


def download(page, path):
    with page.expect_download() as request:
        page.locator("#imb-review-export").click()
    request.value.save_as(path)
    return json.loads(path.read_text(encoding="utf-8"))


def upload(page, path, confirm=None):
    if confirm is not None:
        page.once("dialog", lambda dialog: dialog.accept() if confirm else dialog.dismiss())
    with page.expect_file_chooser() as request:
        page.locator("#imb-review-import").click()
    request.value.set_files(path)


def test_six_point_review_uses_real_controls_and_survives_title_edit(tmp_path):
    source = ROOT / "assets/examples/csv-points/places.csv"
    dist = tmp_path / "dist"
    args = ["run", str(source), "--crs", "EPSG:4326", "--x", "longitude", "--y", "latitude",
            "--id-field", "place_id", "--label-field", "name", "--search-fields", "name",
            "--filter-fields", "status", "--no-basemap", "--out", str(dist)]
    assert main(args) == 0
    path = dist / "map.html"
    bundle = tmp_path / "review.json"
    text = '<img src=x onerror="window.reviewExecuted=true">'
    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        ctx, page = open_map(browser, path)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        assert page.locator("#imb-review-panel").count() == 0
        page.locator("#imb-list [data-feature-id='P-001']").click()
        toggle(page)
        page.locator("#imb-review-new-object").click()
        page.locator("#imb-review-draw-point").click()
        shield = page.locator(".imb-review-drawing")
        shield.click(position={"x": 60, "y": 120})
        page.locator("#imb-review-finish").click()
        assert page.evaluate("window.__interactiveMapBuilderQA.selectedId") == "P-001"
        save(page, text)
        assert page.locator(".imb-review-export-state").get_attribute("data-dirty") == "true"
        data = download(page, bundle)
        item = data["records"][0]
        assert item["target"]["layer_id"] == "places" and item["target"]["feature_id"] == "P-001"
        assert item["target"]["stable_id"] and item["geometry"]["type"] == "Point"
        assert -180 <= item["geometry"]["coordinates"][0] <= 180
        assert item["note"] == text and item["status"] == "approved"
        upload(page, bundle)
        page.get_by_text("Imported 0. Kept local records for 0 conflicts.", exact=True).wait_for()
        duplicate = tmp_path / "duplicate.json"
        duplicate.write_text(json.dumps({**data, "records": [{**item, "note": "other copy"}]}),
                             encoding="utf-8")
        upload(page, duplicate)
        page.get_by_text("Imported 0. Kept local records for 1 conflicts.", exact=True).wait_for()
        assert text in page.locator("[data-review-id]").inner_text()
        assert not page.evaluate("window.reviewExecuted")
        snapshot = page.evaluate("window.__interactiveMapBuilderQA.actions.exportViewHTML()")
        assert item["id"] not in snapshot and "reviewExecuted=true" not in snapshot
        for _ in range(10):
            toggle(page)
            assert page.locator("#imb-review-panel").count() == 0
            toggle(page)
        assert page.locator("[data-review-id]").count() == 1
        toggle(page)
        page.locator("#imb-search").fill("no-record-in-fixture")
        page.wait_for_function("window.__interactiveMapBuilderQA.visibleRecordCount === 0")
        page.locator("#imb-search").fill("")
        page.wait_for_function("window.__interactiveMapBuilderQA.visibleRecordCount === 6")
        assert not errors
        ctx.close()

        assert main(["edit", "--dist", str(dist), "--title", "Revised points"]) == 0
        ctx, page = open_map(browser, path, (390, 844), block_storage=True)
        toggle(page)
        page.get_by_text("Local caching is unavailable.", exact=False).wait_for()
        upload(page, bundle)
        page.locator("[data-review-id]").wait_for()
        assert page.locator("[data-review-id]").get_attribute("data-match") == "matched"
        assert download(page, tmp_path / "roundtrip.json")["records"] == data["records"]
        assert page.title() == "Revised points"
        toggle(page)
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        ctx.close()
        browser.close()


def test_multilayer_review_keeps_scoped_matches_and_original_notes(tmp_path):
    def write_layer(name, title, include=True):
        features = [
            {"type": "Feature", "properties": {"id": "other", "name": "Other"},
             "geometry": {"type": "Point", "coordinates": [120.03, 30.03]}}
        ]
        if include:
            features.append({"type": "Feature", "properties": {"id": "shared", "name": title},
                             "geometry": {"type": "Point", "coordinates": [120, 30]}})
        (tmp_path / f"{name}.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": features}),
                                                  encoding="utf-8")

    write_layer("alpha", "Alpha object")
    write_layer("beta", "Beta object")
    spec = {"schema_version": "1.2", "template": "multilayer", "title": "Scoped layers", "basemaps": [],
            "layers": [{"id": name, "name": name, "source": {"path": f"{name}.geojson"}, "id_field": "id",
                        "label_field": "name", "search_fields": ["name"]} for name in ("alpha", "beta")]}
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    original = tmp_path / "original"
    build_map(spec_file, original)
    bundle = tmp_path / "review.json"
    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        ctx, page = open_map(browser, original / "map.html")
        toggle(page)
        page.locator("#imb-feature-type-select").select_option("alpha")
        page.locator("#imb-list").get_by_text("Alpha object", exact=True).click()
        page.locator("#imb-review-new-object").click()
        save(page, "Keep this original opinion")
        page.locator("#imb-review-layer").select_option("beta")
        page.locator("#imb-review-new-layer").click()
        save(page, "Beta is unchanged")
        page.locator("#imb-review-new-area").click()
        page.locator("#imb-review-draw-linestring").click()
        shield = page.locator(".imb-review-drawing")
        shield.click(position={"x": 70, "y": 115})
        shield.click(position={"x": 100, "y": 140})
        page.locator("#imb-review-undo").click()
        assert page.locator("#imb-review-finish").is_disabled()
        shield.click(position={"x": 120, "y": 135})
        page.locator("#imb-review-finish").click()
        save(page, "Check this area line", "needs_change")
        data = download(page, bundle)
        assert len(data["records"]) == 3 and data["records"][2]["geometry"]["type"] == "LineString"
        ctx.close()

        style_spec = tmp_path / "style.json"
        style_spec.write_text(json.dumps({**spec, "layers": [
            {**layer, "style": {"color": "#365268"}} for layer in spec["layers"]
        ]}), encoding="utf-8")
        styled = tmp_path / "styled"
        build_map(style_spec, styled)
        ctx, page = open_map(browser, styled / "map.html")
        toggle(page)
        upload(page, bundle)
        page.locator("[data-review-id]").first.wait_for()
        assert page.locator('[data-match="matched"]').count() == 3
        assert download(page, tmp_path / "style-roundtrip.json")["records"] == data["records"]
        ctx.close()

        write_layer("alpha", "Explicit attribute revision")
        modified = tmp_path / "modified"
        build_map(spec_file, modified)
        ctx, page = open_map(browser, modified / "map.html")
        toggle(page)
        upload(page, bundle, confirm=False)
        page.get_by_text("Import cancelled.", exact=True).wait_for()
        assert page.locator("[data-review-id]").count() == 0
        upload(page, bundle, confirm=True)
        row = page.locator(f'[data-review-id="{data["records"][0]["id"]}"]')
        row.wait_for()
        assert row.get_attribute("data-match") == "recheck"
        assert row.get_attribute("data-status") == "needs_verification"
        assert page.locator('[data-match="matched"]').count() == 1
        page.locator("#imb-review-filter-status").select_option("approved")
        assert page.locator("[data-review-id]").count() == 1
        page.locator("#imb-review-filter-status").select_option("")
        assert page.locator('[data-match="recheck"]').count() == 2

        damaged = dict(data)
        damaged["records"] = [*data["records"][:-1],
                             {**data["records"][-1], "geometry": {"type": "Point", "coordinates": [999, 30]}}]
        invalid = tmp_path / "invalid.json"
        invalid.write_text(json.dumps(damaged), encoding="utf-8")
        upload(page, invalid)
        page.get_by_text("Could not import this review JSON.", exact=False).wait_for()
        assert page.locator("[data-review-id]").count() == 3
        assert download(page, tmp_path / "unchanged.json")["records"] == data["records"]
        row.get_by_role("button", name="Edit").click()
        save(page, data["records"][0]["note"], "approved")
        assert row.get_attribute("data-match") == "matched"
        assert row.get_attribute("data-status") == "approved"
        page.once("dialog", lambda dialog: dialog.accept())
        row.get_by_role("button", name="Delete").click()
        assert page.locator("[data-review-id]").count() == 2
        ctx.close()

        write_layer("alpha", "", include=False)
        deleted = tmp_path / "deleted"
        build_map(spec_file, deleted)
        ctx, page = open_map(browser, deleted / "map.html")
        toggle(page)
        upload(page, bundle, confirm=True)
        page.locator('[data-match="unmatched"]').wait_for()
        assert page.locator('[data-match="unmatched"]').count() == 1
        assert "Keep this original opinion" in page.locator('[data-match="unmatched"]').inner_text()
        assert page.locator('[data-match="matched"]').count() == 1
        ctx.close()
        browser.close()
