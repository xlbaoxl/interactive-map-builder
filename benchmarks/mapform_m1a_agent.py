"""Independently open the M0 six-point task and archive measured Codex CLI usage."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

from mapform_m0 import read_json, sha256, write_json

TITLES = {"initial": "Service locations", "followup": "Service locations — revised"}
TOOLS = {"command_execution", "file_change", "mcp_tool_call", "collab_agent_tool_call", "web_search", "todo_list"}
ROOT = Path(__file__).resolve().parents[1]


def check(workspace, output, phase, dist):
    from playwright.sync_api import sync_playwright

    html = dist / "map.html"
    source = workspace / "assets/examples/csv-points/places.csv"
    with source.open(encoding="utf-8-sig", newline="") as handle:
        expected = {row["place_id"]: row for row in csv.DictReader(handle)}
    spec = read_json(dist / "map_spec.json")
    report = read_json(dist / "build_report.json")
    verification = subprocess.run([sys.executable, str(workspace / "scripts/cli.py"),
                                   "verify", "--dist", str(dist)],
                                  capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    if verification.returncode:
        diagnostic = verification.stderr.replace(str(workspace), "<workspace>")
        raise RuntimeError(diagnostic.strip())
    feature_count = report["performance"]["feature_count"]
    assert spec["title"] == TITLES[phase] and spec["locale"] == "en-US"
    assert not spec.get("basemaps") and not spec.get("static", {}).get("enabled")
    layer = spec["layers"][0]
    assert layer["id_field"] == "place_id" and "name" in layer["search_fields"] and "status" in layer["filter_fields"]
    assert feature_count == len(expected) == 6
    expected_hash = sha256(source)
    assert report["layers"][0]["source"]["sha256"] == expected_hash
    assert sha256((dist / layer["source"]["path"]).resolve()) == expected_hash

    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800}, offline=True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(html.as_uri())
        page.wait_for_function("document.documentElement.dataset.imbReady === 'true'")
        qa = page.evaluate("window.__interactiveMapBuilderQA")
        assert qa["ready"] and qa["recordCount"] == qa["mapFeatureCount"] == len(expected)
        assert qa["visibleRecordCount"] == qa["renderedListCount"] == len(expected)
        assert page.title() == TITLES[phase] and TITLES[phase] in page.locator("#imb-app").inner_text()
        payload = page.evaluate("JSON.parse(document.getElementById('imb-data').textContent)")
        by_id = {feature["id"]: feature for feature in payload["layers"][0]["feature_collection"]["features"]}
        assert by_id.keys() == expected.keys()
        for identifier, row in expected.items():
            point = by_id[identifier]
            assert point["properties"]["name"] == row["name"]
            assert point["properties"]["status"] == row["status"]
            assert point["geometry"]["type"] == "Point"
            assert all(abs(coordinate - float(row[field])) < 1e-7
                       for coordinate, field in zip(point["geometry"]["coordinates"], ("longitude", "latitude")))
        page.screenshot(path=output / f"{phase}.png")
        cards = "#imb-list [data-feature-id]"
        assert sorted(page.locator(cards).evaluate_all("cards => cards.map(card => card.dataset.featureId)")) == sorted(expected)
        open_value = "\u5f00\u653e"
        select = page.locator("select").filter(has=page.locator(f'option[value="{open_value}"]'))
        if select.count():
            select.select_option(open_value)
        else:
            assert page.evaluate("""values => values.every(
              value => window.__interactiveMapBuilderQA.actions.toggleCategory('status', value))""",
                                 ["\u89c4\u5212", "\u8bc4\u4f30"])
        assert page.evaluate("window.__interactiveMapBuilderQA.visibleRecordCount") == 2
        page.locator("#imb-search").fill("\u4e2d\u592e")
        page.wait_for_function("window.__interactiveMapBuilderQA.visibleRecordCount === 1")
        assert page.locator(cards).count() == 1
        selected_id = page.locator(cards).get_attribute("data-feature-id")
        assert selected_id == "P-002"
        assert not errors and not page.evaluate("window.__interactiveMapBuilderQA.errors")
        version = browser.version
        browser.close()

    config = {key: value for key, value in spec.items() if key != "title"}
    config_hash = hashlib.sha256(json.dumps(config, sort_keys=True).encode("utf-8")).hexdigest()
    shutil.copy2(html, output / f"{phase}.html")
    return {"status": "pass", "title": spec["title"], "features": feature_count, "stable_ids": sorted(expected),
            "source_sha256": expected_hash, "html_sha256": sha256(html), "html_bytes": html.stat().st_size,
            "config_without_title_sha256": config_hash, "open_status_count": 2, "search_with_open_id": selected_id,
            "python_used_to_build": report["environment"]["python"], "build_packages": report["environment"]["packages"],
            "manifest_verified": True, "chromium": version, "screenshot": f"{phase}.png",
            "opened_original_delivery": dist == workspace / "m0-agent-dist"}


def events(path):
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue


def summarize(output):
    data = json.loads((output / "metadata.json").read_text(encoding="utf-8-sig"))
    data["additional_user_turns"] = 0
    threads, previous = [], None
    for trial in data["trials"]:
        phase = trial["phase"]
        rows = list(events(output / f"{phase}.jsonl"))
        threads.append(next((row["thread_id"] for row in rows if row["type"] == "thread.started"), None))
        items = {row["item"]["id"]: row["item"] for row in rows if "item" in row}
        tools = Counter(item["type"] for item in items.values() if item["type"] in TOOLS)
        commands = [item for item in items.values() if item["type"] == "command_execution"]
        actions = Counter()
        for item in commands:
            calls = re.findall(r"(?:scripts[/\\]+(?:cli|map_builder)\.py|interactive-map-builder)[\"']?\s+"
                               r"(run|build|edit|inspect|init-spec|verify|doctor|update)\b", item["command"], re.I)
            for action in calls:
                actions[f"{action.lower()}_{'pass' if item.get('exit_code') == 0 else 'other'}"] += 1
        trial.update(tool_items=sum(tools.values()), tool_types=dict(tools), cli_actions=dict(actions),
                     failed_shell_commands=sum(item.get("exit_code") not in (0, None) for item in commands))
        skill_reads = [re.sub(r"[/\\]+", "/", item["command"].lower()) for item in commands
                       if "get-content" in item["command"].lower() and "skill.md" in item["command"].lower()]
        installed = sum("/skills/interactive-map-builder/skill.md" in cmd for cmd in skill_reads)
        trial["skill_read_items"] = {"workspace": len(skill_reads) - installed, "installed": installed}
        trial["independent"] = read_json(output / f"{phase}-check.json")
        permission = output / f"{phase}-permission.json"
        if permission.is_file():
            trial["original_delivery_read"] = read_json(permission)
        latest = next((row.get("usage") for row in reversed(rows) if row["type"] == "turn.completed"), None)
        trial["thread_total"] = latest
        trial["usage"] = None
        if latest and any(latest.values()) and (phase == "initial" or (threads[0] == threads[-1] and previous)):
            baseline = previous or dict.fromkeys(latest, 0)
            usage = {key: value - baseline[key] for key, value in latest.items()}
            if min(usage.values()) >= 0:
                usage["uncached_input_tokens"] = usage["input_tokens"] - usage["cached_input_tokens"]
                trial["usage"] = usage
        if latest:
            previous = latest
    data["same_session"] = len(threads) == 2 and threads[0] is not None and threads[0] == threads[1]
    data["title_only_config_preserved"] = (
        len(data["trials"]) == 2 and all(t["independent"]["status"] == "pass" for t in data["trials"])
        and data["trials"][0]["independent"]["config_without_title_sha256"]
        == data["trials"][1]["independent"]["config_without_title_sha256"]
    )
    write_json(output / "result.json", data)
    return 0 if data["same_session"] and data["title_only_config_preserved"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "export", "summarize"))
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--phase", choices=tuple(TITLES))
    parser.add_argument("--delivery", type=Path)
    args = parser.parse_args()
    workspace, output = args.workspace.resolve(), args.output.resolve()
    if args.command == "summarize":
        return summarize(output)
    if args.command == "export":
        # Read in the same workspace sandbox, then check the byte-for-byte snapshot outside it.
        shutil.copytree(workspace / "m0-agent-dist", output, dirs_exist_ok=True)
        return 0
    try:
        dist = args.delivery.resolve() if args.delivery else workspace / "m0-agent-dist"
        result = check(workspace, output, args.phase, dist)
    except Exception as exc:
        message = str(exc).splitlines()
        detail = message[0] if message else ""
        for private in (str(workspace), str(workspace).replace("\\", "\\\\"), workspace.as_uri()):
            detail = detail.replace(private, "<workspace>")
        result = {"status": "fail", "error": type(exc).__name__,
                  "detail": detail}
    write_json(output / f"{args.phase}-check.json", result)
    print(f"{args.phase} independent check: {result['status']}")
    if result["status"] == "pass":
        return 0
    return 3 if result.get("error") == "PermissionError" else 1


if __name__ == "__main__":
    raise SystemExit(main())
