"""Verify a delivery with filesystem and JSON checks only."""

from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from .delivery import (
    CORE_OUTPUTS,
    DELIVERY_MANIFEST_NAME,
    KNOWN_STATIC_OUTPUTS,
    DeliveryError,
    safe_relative_path,
    target_path as delivery_target_path,
    verify_delivery_manifest,
)
from .report import sha256_file, validate_file_signature


class BuildError(RuntimeError):
    """Raised when a build or delivery cannot meet its declared contract."""


def verify_dist(out_dir: Path) -> Dict[str, Any]:
    destination = out_dir.resolve()
    report_path = destination / "build_report.json"
    if not report_path.is_file():
        raise BuildError(f"Missing build report: {report_path}")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BuildError(f"Unreadable build report: {report_path}") from exc

    errors: List[str] = []
    if not isinstance(report, Mapping):
        errors.append("Build report must be a JSON object.")
        report = {}
    if report.get("schema_version") != "1.0":
        errors.append("Build report has an unsupported schema version.")
    if report.get("status") != "pass":
        errors.append("Build report status is not pass.")

    outputs = report.get("outputs", [])
    if not isinstance(outputs, list):
        errors.append("Build report outputs must be an array.")
        outputs = []
    report_paths = set()
    folded = set()
    for entry in outputs:
        if not isinstance(entry, Mapping):
            errors.append("Build report contains a non-object output entry.")
            continue
        try:
            relative = safe_relative_path(entry.get("path"))
            path = delivery_target_path(destination, relative)
        except DeliveryError as exc:
            errors.append(str(exc))
            continue
        if relative in report_paths or relative.casefold() in folded:
            errors.append(f"Build report contains a duplicate output path: {relative}.")
            continue
        report_paths.add(relative)
        folded.add(relative.casefold())
        if not path.is_file() or path.is_symlink():
            errors.append(f"Missing output: {relative}")
            continue
        try:
            expected_bytes = int(entry.get("bytes", -1))
        except (TypeError, ValueError):
            expected_bytes = -1
        if path.stat().st_size != expected_bytes:
            errors.append(f"Size mismatch: {relative}")
        expected_sha = str(entry.get("sha256") or "").casefold()
        if sha256_file(path) != expected_sha:
            errors.append(f"SHA-256 mismatch: {relative}")
        if not validate_file_signature(path):
            errors.append(f"Invalid file signature: {relative}")

    for name in CORE_OUTPUTS:
        if not (destination / name).is_file():
            errors.append(f"Missing required delivery output: {name}")

    _manifest, manifest_paths, manifest_errors = verify_delivery_manifest(destination)
    errors.extend(manifest_errors)
    required_manifest_paths = set(CORE_OUTPUTS) - {DELIVERY_MANIFEST_NAME}
    for name in sorted(required_manifest_paths - manifest_paths):
        errors.append(f"Required delivery output is not managed by the manifest: {name}")
    for name in sorted(report_paths - manifest_paths):
        errors.append(f"Build-report output is not managed by the manifest: {name}")

    try:
        spec = json.loads((destination / "map_spec.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        spec = {}
        errors.append("Resolved map_spec.json is unreadable.")
    expected_static = set()
    static = spec.get("static", {}) if isinstance(spec, Mapping) else {}
    if isinstance(static, Mapping) and static.get("enabled") is True:
        presets = static.get("presets", [])
        if "slide-16x9" in presets:
            expected_static.add("map_slide_16x9.png")
        if "paper" in presets:
            expected_static.update({"map_paper.png", "map_paper.svg", "map_paper.pdf"})
    for name in KNOWN_STATIC_OUTPUTS:
        path = destination / name
        if name in expected_static:
            if not path.is_file():
                errors.append(f"Missing expected static output: {name}")
            if name not in manifest_paths:
                errors.append(f"Expected static output is not managed by the manifest: {name}")
        elif path.exists():
            errors.append(f"Unexpected stale static output: {name}")

    html_entries = [value for value in report_paths if value.lower().endswith(".html")]
    for relative in html_entries:
        html_path = delivery_target_path(destination, relative)
        html_text = html_path.read_text(encoding="utf-8")
        if "__interactiveMapBuilderQA" not in html_text:
            errors.append(f"HTML is missing the QA interface: {relative}")
        if "https://unpkg.com/leaflet" in html_text or "cdnjs.cloudflare.com" in html_text:
            errors.append(f"HTML UI unexpectedly depends on a CDN: {relative}")
    if errors:
        raise BuildError("Verification failed:\n- " + "\n- ".join(errors))
    return {
        "status": "pass",
        "verified_outputs": len(manifest_paths) + 1,
        "report": str(report_path),
        "manifest": str(destination / DELIVERY_MANIFEST_NAME),
    }


def browser_verification(dist: Path, screenshots: Optional[str] = None) -> dict:
    from .browser_verify import BrowserUnavailable, verify_browser

    try:
        return verify_browser(dist, screenshots)
    except BrowserUnavailable as exc:
        return {"status": "unavailable", "error": str(exc)}
    except (OSError, ValueError) as exc:
        return {"status": "fail", "error": str(exc)}


def verify_command(args: Namespace) -> int:
    dist = Path(args.dist).resolve()
    try:
        result = verify_dist(dist)
    except (BuildError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.browser or args.screenshots:
        result["browser"] = browser_verification(dist, args.screenshots)
        if result["browser"]["status"] != "pass":
            result["status"] = "fail"
            print(f"ERROR: {result['browser']['error']}", file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "pass" else 2
