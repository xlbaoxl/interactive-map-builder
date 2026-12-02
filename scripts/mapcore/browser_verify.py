"""Optional offline Chromium checks on the actual delivery HTML."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional
from uuid import uuid4


class BrowserUnavailable(ValueError):
    """Chromium could not be started in this environment."""


def verify_browser(dist: Path, screenshots: Optional[str] = None) -> dict:
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise BrowserUnavailable("Browser verification requires the browser extra and Chromium. "
                                 "Install .[browser] and run python -m playwright install chromium.") from exc

    dist = Path(dist).resolve()
    report = json.loads((dist / "build_report.json").read_text(encoding="utf-8"))
    expected = {layer["id"]: layer["rendered_count"] for layer in report["layers"]}
    output = Path(screenshots).resolve() if screenshots else None
    if output:
        output.mkdir(parents=True, exist_ok=True)
    viewports = {}
    try:
        with sync_playwright() as driver:
            try:
                browser = driver.chromium.launch()
            except Error as exc:
                raise BrowserUnavailable(f"Could not launch Chromium: {exc}") from exc
            for name, width, height in (("desktop", 1280, 800), ("narrow", 390, 844)):
                page = browser.new_page(viewport={"width": width, "height": height}, offline=True)
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.goto((dist / "map.html").as_uri(), wait_until="domcontentloaded")
                page.wait_for_function("window.__interactiveMapBuilderQA?.ready")
                qa = page.evaluate(
                    "() => { const {layerCounts, template, recordCount} = window.__interactiveMapBuilderQA;"
                    " return {layerCounts, template, recordCount}; }"
                )
                if qa["layerCounts"] != expected or qa["template"] != report["template"]:
                    raise ValueError(f"Browser layer counts or template differ from the build on {name}.")
                box = page.locator("#imb-map").bounding_box()
                if not box or min(box["height"], box["width"]) <= 0:
                    raise ValueError(f"Map is hidden on the {name} viewport.")
                if page.evaluate(
                    "document.documentElement.scrollWidth > innerWidth + 1 || "
                    "document.querySelector('#imb-app').scrollWidth > document.querySelector('#imb-app').clientWidth + 1"
                ):
                    raise ValueError(f"Page overflows horizontally on the {name} viewport.")
                result = {"viewport": [width, height], "layer_counts": qa["layerCounts"]}
                if output:
                    target = output / f"{name}.png"
                    page.screenshot(path=str(target))
                    result["screenshot"] = str(target)
                if qa["template"] == "multilayer":
                    layer_id = next(iter(expected))
                    page.locator("#imb-feature-type-select").select_option(layer_id)
                    baseline = expected[layer_id]
                else:
                    baseline = qa["recordCount"]
                # Clear any configured initial query before exercising the debounced input.
                search = page.locator("#imb-search")
                count_matches = "n => window.__interactiveMapBuilderQA.visibleRecordCount === n"
                search.fill("")
                page.wait_for_function(count_matches, arg=baseline)
                search.fill(f"imb-verify-{uuid4().hex}")
                page.wait_for_function("window.__interactiveMapBuilderQA.visibleRecordCount === 0")
                search.fill("")
                page.wait_for_function(count_matches, arg=baseline)
                first = page.locator("#imb-list [data-feature-id]").first
                selected_id = first.get_attribute("data-feature-id")
                first.click()
                page.wait_for_function(
                    "id => document.querySelector('#imb-list [aria-selected=true]')?.dataset.featureId === id",
                    arg=selected_id,
                )
                errors.extend(page.evaluate("window.__interactiveMapBuilderQA.errors"))
                if errors:
                    raise ValueError(f"Browser errors on {name}: " + ", ".join(errors))
                result["search_and_clear"] = True
                result["list_selection"] = True
                viewports[name] = result
                page.close()
            browser.close()
    except Error as exc:
        raise ValueError(f"Chromium verification failed: {exc}") from exc
    return {"status": "pass", "offline": True, "viewports": viewports}
