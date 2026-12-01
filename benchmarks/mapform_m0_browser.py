"""Measure the delivered file:// maps in the locally installed Chromium."""
from __future__ import annotations

import argparse
import math
import re
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Error, TimeoutError, sync_playwright

from mapform_m0 import ROOT, command, git, read_json, write_json

VIEWPORT = {"width": 1280, "height": 800}
SCREENSHOTS = {"multilayer-demo", "parcel-demo", "poi-10000"}
READY = "document.documentElement.dataset.imbReady === 'true'"
QA = "window.__interactiveMapBuilderQA"
INIT = """
() => {
  new MutationObserver((_, observer) => {
    if (document.documentElement?.dataset.imbReady === 'true') {
      observer.disconnect();
      window.__m0ReadyMs = performance.now();
      requestAnimationFrame(() => { window.__m0ReadyFrameMs = performance.now(); });
    }
  }).observe(document, {subtree: true, attributes: true, attributeFilter: ['data-imb-ready']});
  document.addEventListener('input', event => {
    if (event.target.id === 'imb-search') window.__m0InputAt = performance.now();
  }, true);
}
"""


def distribution(values):
    if not values:
        return {"n": 0, "median_ms": None, "p95_ms": None, "samples_ms": []}
    return {"n": len(values), "median_ms": statistics.median(values),
            "p95_ms": sorted(values)[math.ceil(0.95 * len(values)) - 1], "samples_ms": values}


def search_trial(page, value, expected):
    page.locator("#imb-search").fill(value)
    page.wait_for_function(f"n => {QA}.visibleRecordCount === n", arg=expected, timeout=5000)
    sample = page.evaluate("""expected => new Promise(resolve => requestAnimationFrame(() => {
      const qa = window.__interactiveMapBuilderQA;
      const cards = [...document.querySelectorAll('#imb-list [data-feature-id]')];
      resolve({ms: performance.now() - window.__m0InputAt, count: qa.visibleRecordCount,
               mapFeatures: qa.mapFeatureCount, cards: cards.length,
               id: expected === 1 ? cards[0]?.dataset.featureId : null});
    }))""", expected)
    assert sample["count"] == sample["mapFeatures"] == expected, sample
    assert sample["cards"] == min(expected, 100), sample
    if value:
        assert sample["id"] == value, sample
    return round(sample["ms"], 3)


def interactions(page, result):
    search, clear = [], []
    for _ in range(20):
        search.append(search_trial(page, "p-000000", 1))
        clear.append(search_trial(page, "", 10000))
    result["search"] = distribution(search)
    result["clear"] = distribution(clear)

    categories = {}
    values = ("service", "retail", "education", "health")
    for category in values:
        trial = page.evaluate("""others => new Promise(resolve => {
          const qa = window.__interactiveMapBuilderQA;
          qa.actions.resetFilters();
          requestAnimationFrame(() => {
            const start = performance.now();
            const changed = others.map(value => qa.actions.toggleCategory('category', value));
            requestAnimationFrame(() => resolve({changed, visible_records: qa.visibleRecordCount,
              rendered_list: qa.renderedListCount, map_features: qa.mapFeatureCount,
              ms: performance.now() - start}));
          });
        })""", [value for value in values if value != category])
        categories[category] = trial
        result["categories"] = categories
        assert all(trial["changed"]) and trial["visible_records"] == trial["map_features"] == 2500, trial
        assert trial["rendered_list"] == 100, trial
    page.evaluate(f"{QA}.actions.resetFilters()")
    assert page.evaluate(f"{QA}.visibleRecordCount") == 10000

    view = f"{QA}.actions.captureViewState().map"
    before = page.evaluate(view)
    page.locator(".leaflet-control-zoom-in").click()
    page.wait_for_function(f"z => {view}.zoom > z", arg=before["zoom"], timeout=5000)
    zoomed = page.evaluate(view)
    bounds = page.locator("#imb-map").bounding_box()
    x, y = bounds["x"] + bounds["width"] * 0.5, bounds["y"] + bounds["height"] * 0.6
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 90, y + 45, steps=12)
    page.mouse.up()
    page.wait_for_function(f"c => JSON.stringify({view}.center) !== JSON.stringify(c)",
                           arg=zoomed["center"], timeout=5000)
    result["zoom_and_drag"] = {"initial": before, "after_zoom": zoomed, "after_drag": page.evaluate(view)}


def read_ready(page):
    page.wait_for_function(READY)
    page.wait_for_function("Number.isFinite(window.__m0ReadyFrameMs)")
    return page.evaluate("""() => {
      const q = window.__interactiveMapBuilderQA;
      return {ready: q.ready, errors: q.errors, layer_counts: q.layerCounts, map_features: q.mapFeatureCount,
        template: q.template, records: q.recordCount, visible: q.visibleRecordCount,
        rendered_list: q.renderedListCount, cards: document.querySelectorAll('#imb-list [data-feature-id]').length,
        ready_ms: window.__m0ReadyMs, ready_frame_ms: window.__m0ReadyFrameMs};
    }""")


def measure(browser, dist, spec, case, expected, out, repeat, timeout):
    page = browser.new_page(viewport=VIEWPORT, device_scale_factor=1, service_workers="block")
    page.set_default_timeout(timeout)
    result = {"repeat": repeat, "status": "fail", "page_errors": [], "console_errors": [], "blocked_hosts": {}}
    hosts = Counter()

    def block(route):
        hosts[urlparse(route.request.url).netloc] += 1
        route.abort()

    page.route(re.compile(r"^https?://"), block)
    page.on("pageerror", lambda err: result["page_errors"].append(str(err)))
    page.on("console", lambda msg: result["console_errors"].append(msg.text) if msg.type == "error" else None)
    page.add_init_script(f"({INIT})()")
    start = time.perf_counter()
    phase = "navigation"
    try:
        page.goto((dist / "map.html").as_uri(), wait_until="commit")
        phase = "readiness"
        initial = result["initial"] = read_ready(page)
        result["driver_ready_ms"] = round((time.perf_counter() - start) * 1000, 3)
        phase = "count_validation"
        total = sum(expected.values())
        assert initial["ready"] and not initial["errors"] and initial["layer_counts"] == expected, initial
        assert initial["records"] == total and initial["map_features"] == total, initial
        assert initial["template"] == spec["template"]
        if spec["template"] == "map-list":
            records = expected[spec["primary_layer"]]
            batch = max(20, spec.get("list", {}).get("batch_size", 200))
            assert initial["visible"] == records and initial["rendered_list"] == min(records, batch), initial
            assert initial["cards"] == initial["rendered_list"], initial
        else:
            assert initial["visible"] == initial["rendered_list"] == initial["cards"] == 0, initial

        if repeat == 1 and case in SCREENSHOTS:
            phase = "screenshot"
            page.screenshot(path=str(out / f"{case}.png"))
            result["screenshot"] = f"{case}.png"
        if repeat == 1 and case == "poi-10000":
            phase = "interactions"
            result["interactions"] = {}
            interactions(page, result["interactions"])
        assert not result["page_errors"] and not result["console_errors"], result
        assert not page.evaluate(f"{QA}.errors")
        result["status"] = "pass"
    except (AssertionError, Error) as exc:
        result.update(status="timeout" if isinstance(exc, TimeoutError) else "fail", phase=phase,
                      error=str(exc).replace((dist / "map.html").as_uri(), "map.html")[:1500],
                      elapsed_ms=round((time.perf_counter() - start) * 1000, 3))
    finally:
        result["blocked_hosts"] = dict(hosts)
        page.close()
    return result


def online_basemap(browser, out, timeout):
    from demo_projects import prepare_demo_project

    path = prepare_demo_project("csv-points", examples_root=ROOT / "assets" / "examples",
                                destination=out / "online-project", locale="en-US")
    spec = read_json(path)
    spec["static"] = {"enabled": False}
    write_json(path, spec)
    dist = out / "online-dist"
    step = command(["build", "--spec", path, "--out", dist], out / "online-build.log", 180)
    data = {"build": step, "default": spec["basemaps"][0], "page_errors": [], "console_errors": [],
            "response_status_counts": {}, "failed_requests": []}
    if step["exit"] != 0:
        return {**data, "status": "build_failed"}
    page = browser.new_page(viewport=VIEWPORT, device_scale_factor=1, service_workers="block")
    page.set_default_timeout(timeout)
    statuses = Counter()
    page.on("response", lambda r: statuses.update([f"{urlparse(r.url).netloc} {r.status}"])
            if r.url.startswith(("http:", "https:")) else None)
    page.on("requestfailed", lambda r: data["failed_requests"].append(
        {"host": urlparse(r.url).netloc, "failure": r.failure}) if r.url.startswith(("http:", "https:")) else None)
    page.on("pageerror", lambda e: data["page_errors"].append(str(e)))
    page.on("console", lambda m: data["console_errors"].append(m.text) if m.type == "error" else None)
    page.add_init_script(f"({INIT})()")
    try:
        page.goto((dist / "map.html").as_uri(), wait_until="commit")
        data["business_map"] = read_ready(page)
        elapsed = page.wait_for_function(
            f"['ready', 'unavailable'].includes({QA}.basemapStatus) && "
            f"({QA}.basemapStatus !== 'unavailable' || {QA}.basemapFallback) && performance.now()"
        ).json_value()
        data["basemap_status_observed_ms"] = elapsed
        data["basemap"] = page.evaluate(f"""() => ({{
          name: {QA}.activeBasemap, status: {QA}.basemapStatus,
          fallback: {QA}.basemapFallback, diagnostics: {QA}.basemapDiagnostics,
          canvas_count: document.querySelectorAll('canvas.maplibregl-canvas').length
        }})""")
        data["status"] = data["basemap"]["status"]
        page.screenshot(path=str(out / "online-basemap.png"))
        data["screenshot"] = "online-basemap.png"
    except Error as exc:
        data.update(status="timeout" if isinstance(exc, TimeoutError) else "fail",
                    error=str(exc).replace((dist / "map.html").as_uri(), "map.html")[:1500])
    finally:
        data["response_status_counts"] = dict(statuses)
        page.close()
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--standard", type=Path, required=True)
    parser.add_argument("--stress", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout-ms", type=int, default=20000)
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True)
    sys.path.insert(0, str(ROOT / "scripts"))
    output = {"actual_commit": git("rev-parse", "HEAD"), "viewport": VIEWPORT, "device_scale_factor": 1,
              "headless": True, "network_offline": "Abort all HTTP(S) requests; service workers blocked",
              "timeout_ms_per_operation": args.timeout_ms, "cases": {},
              "missing": {"browser_memory": "No isolated, reliable browser memory measurement.",
                          "fps": "Next frame marker measures readiness, not sustained frame rate."}}
    target = args.out / "browser.json"
    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        output["chromium_version"] = browser.version
        for group, attempts in ((args.standard, 3), (args.stress, 1)):
            for case in read_json(group / "summary.json")["cases"]:
                name = case["case"]
                case_dir = group / name
                spec = read_json(case_dir / "project" / "map_spec.json")
                rows = read_json(case_dir / "results.json")["runs"]
                html_dirs = [p for p in sorted(case_dir.glob("dist-r*")) if (p / "map.html").is_file()]
                expected = {item["layer"]: item["features"] for item in case.get("inputs", [])}
                runs = []
                for repeat in range(1, attempts + 1):
                    print(f"{name} navigation {repeat}/{attempts}", flush=True)
                    if html_dirs:
                        runs.append(measure(browser, html_dirs[-1].resolve(), spec, name, expected,
                                            args.out, repeat, args.timeout_ms))
                    else:
                        runs.append({"repeat": repeat, "status": "missing", "engine_runs": [
                            {step: row[step]["exit"] for step in ("build", "title_edit") if step in row}
                            for row in rows]})
                timings = [run["initial"] for run in runs if "initial" in run]
                output["cases"][name] = {"expected_by_layer": expected, "runs": runs,
                    "ready": distribution([r["ready_ms"] for r in timings]),
                    "ready_next_frame": distribution([r["ready_frame_ms"] for r in timings])}
                write_json(target, output)
        if args.online:
            output["online_basemap"] = online_basemap(browser, args.out, args.timeout_ms)
            write_json(target, output)
        browser.close()
    return 0 if all(run["status"] == "pass" for case in output["cases"].values() for run in case["runs"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
