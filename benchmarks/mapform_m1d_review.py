"""Compare the M0 fixture deliveries with Map review off, on and switched off."""
from __future__ import annotations

import argparse
import statistics
from pathlib import Path

from playwright.sync_api import sync_playwright

from mapform_m0 import read_json, write_json
from mapform_m0_browser import INIT, QA, VIEWPORT, read_ready, search_trial


CASES = ("poi-10000", "multilayer-demo")


def toggle(page):
    page.get_by_role("button", name="Map settings").click()
    page.locator("#imb-extension-review").click()


def nyc_trial(page, value, expected):
    page.locator("#imb-search").fill(value)
    page.wait_for_function(f"n => {QA}.visibleRecordCount === n", arg=expected)
    assert page.locator("#imb-list [data-feature-id]").count() == expected
    if value:
        assert value in page.locator("#imb-list .imb-card-title").inner_text()
    return round(page.evaluate("""() => new Promise(resolve => requestAnimationFrame(
        () => resolve(performance.now() - window.__m0InputAt)))"""), 3)


def trial(browser, root, case, candidate):
    folder = root / case
    result = read_json(folder / "results.json")
    last = result["runs"][-1]["repeat"]
    dist = folder / f"dist-r{last:02}"
    html = dist / "map.html"
    input_counts = {item["layer"]: item["features"] for item in result["inputs"]}
    page = browser.new_page(viewport=VIEWPORT, offline=True)
    page.set_default_timeout(10000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script(f"({INIT})()")
    try:
        page.goto(html.as_uri(), wait_until="commit")
        startup = read_ready(page)
        assert startup["ready"] and not startup["errors"] and startup["layer_counts"] == input_counts
        assert startup["records"] == sum(input_counts.values()) == startup["map_features"]
        if case == "multilayer-demo":
            page.locator("#imb-feature-type-select").select_option("subway_stations")
            page.wait_for_function(f"{QA}.visibleRecordCount === 16")
        panel = page.locator("#imb-review-panel")
        screens = {}
        for mode in (("off", "on", "switched_off") if candidate else ("off",)):
            if mode != "off":
                toggle(page)
            assert panel.count() == (1 if mode == "on" else 0)
            if case == "poi-10000":
                found = search_trial(page, "p-000000", 1)
                cleared = search_trial(page, "", 10000)
            else:
                found = nyc_trial(page, "Atlantic Av", 1)
                cleared = nyc_trial(page, "", 16)
            screens[mode] = {"search_ms": found, "clear_ms": cleared}
        assert not errors and not page.evaluate(f"{QA}.errors"), errors
        return {
            "startup_ready_ms": round(startup["ready_ms"], 3),
            "startup_frame_ms": round(startup["ready_frame_ms"], 3),
            "interactions": screens,
        }
    finally:
        page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path, help="M0 output from baseline checkout")
    parser.add_argument("--candidate", required=True, type=Path, help="M0 output from review checkout")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    evidence = {"cases": {}}
    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        evidence["chromium"] = browser.version
        for case in CASES:
            data = {}
            inputs = None
            for arm, root in (("baseline", args.baseline), ("candidate", args.candidate)):
                engine = read_json(root / case / "results.json")
                assert len(engine["runs"]) >= 3 and all(row["pass"] for row in engine["runs"])
                inputs = inputs or engine["inputs"]
                assert inputs == engine["inputs"]
                data[arm] = {
                    "html_bytes": engine["runs"][-1]["delivery"]["html_bytes"],
                    "build_seconds": [row["build"]["seconds"] for row in engine["runs"]],
                    "browser": [],
                }
            for repeat in range(3):
                order = (("baseline", args.baseline), ("candidate", args.candidate))
                if repeat % 2:
                    order = order[::-1]
                for arm, root in order:
                    data[arm]["browser"].append(trial(browser, root.resolve(), case, arm == "candidate"))
            for arm in data.values():
                arm["median_build_seconds"] = statistics.median(arm["build_seconds"])
                arm["median_startup_frame_ms"] = statistics.median(row["startup_frame_ms"] for row in arm["browser"])
            evidence["cases"][case] = {"inputs": inputs, **data}
        browser.close()
    write_json(args.out, evidence)


if __name__ == "__main__":
    main()
