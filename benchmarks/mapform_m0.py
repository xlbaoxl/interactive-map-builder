#!/usr/bin/env python3
"""Repeatable MapForm M0 offline engine benchmark; no production code changes.

Run from a source checkout with the existing project dependencies installed.
The driver writes only to a new explicitly selected output directory.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

try:
    import psutil
except ImportError:
    psutil = None

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "dfad6449485a8f2bb02386e37d6085029ceb303d"
CLI = ROOT / "scripts" / "cli.py"
CASES = {
    "csv-demo": None,
    "multilayer-demo": None,
    "parcel-demo": None,
    "poi-1000": ("point", 1000),
    "poi-10000": ("point", 10000),
    "poi-50000": ("point", 50000),
    "poi-100000": ("point", 100000),
    "buildings-1000": ("polygon", 1000),
    "buildings-10000": ("polygon", 10000),
}
STANDARD = ("csv-demo", "multilayer-demo", "parcel-demo", "poi-1000", "poi-10000", "buildings-1000")
STRESS = ("poi-50000", "poi-100000", "buildings-10000")
RSS_INTERVAL = 0.05


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def git(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def versions():
    packages = ("geopandas", "pandas", "numpy", "shapely", "pyogrio", "pyproj",
                "Jinja2", "matplotlib", "jsonschema", "requests", "playwright", "psutil")
    result = {}
    for name in packages:
        try:
            result[name] = version(name)
        except PackageNotFoundError:
            result[name] = None
    return result


def fixture(case, project):
    """Fixed synthetic inputs or the repository's existing public demo snapshot."""
    if CASES[case] is None:
        from demo_projects import prepare_demo_project
        example = {"csv-demo": "csv-points", "multilayer-demo": "multilayer",
                   "parcel-demo": "map-list"}[case]
        spec_path = prepare_demo_project(example, examples_root=ROOT / "assets" / "examples",
                                         destination=project, locale="en-US")
        spec = read_json(spec_path)
    else:
        project.mkdir()
        family, n = CASES[case]
        categories = ("service", "retail", "education", "health")
        colors = dict(zip(categories, ("#368286", "#C99348", "#8C739B", "#679B7B")))
        side = math.ceil(math.sqrt(n))
        def xy(i):
            return 118.10 + (i % side) * 0.0005, 39.60 + (i // side) * 0.0005
        if family == "point":
            source = project / "facilities.csv"
            with source.open("w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(("id", "name", "category", "score", "longitude", "latitude"))
                for i in range(n):
                    x, y = xy(i)
                    writer.writerow((f"p-{i:06d}", f"Facility {i:06d}", categories[i % 4],
                                     i % 101, f"{x:.7f}", f"{y:.7f}"))
            source_spec = {"path": source.name, "crs": "EPSG:4326",
                           "geometry": {"type": "lonlat", "x_field": "longitude",
                                        "y_field": "latitude"}}
            prefix, label = "points", "Facilities"
        else:
            source = project / "buildings.geojson"
            def feature(i):
                x, y = xy(i)
                w, h = 0.00030, 0.00016
                coords = [[round(a, 7), round(b, 7)] for a, b in
                          ((x, y), (x+w, y), (x+w, y+h), (x, y+h), (x, y))]
                return {"type": "Feature",
                        "geometry": {"type": "Polygon", "coordinates": [coords]},
                        "properties": {"id": f"b-{i:06d}", "name": f"Building {i:06d}",
                                       "category": categories[i % 4], "score": i % 101}}
            with source.open("w", encoding="utf-8") as f:
                f.write('{"type":"FeatureCollection","features":[')
                for i in range(n):
                    if i:
                        f.write(",")
                    json.dump(feature(i), f, separators=(",", ":"))
                f.write("]}\n")
            source_spec = {"path": source.name}
            prefix, label = "buildings", "Buildings"
        spec_path = project / "map_spec.json"
        spec = {"schema_version": "1.2", "template": "map-list", "locale": "en-US",
                "title": case, "primary_layer": prefix,
                "layers": [{"id": prefix, "name": label, "source": source_spec,
                            "id_field": "id", "label_field": "name",
                            "source_note": "Deterministic synthetic benchmark, not real geography",
                            "search_fields": ["name", "id"], "filter_fields": ["category"],
                            "card_fields": ["category", "score"], "sort_fields": ["name", "score"],
                            "popup_fields": ["name", "category", "score"],
                            "style": {"mode": "categorical", "color_field": "category",
                                      "categories": colors},
                            "simplify": "none"}],
                "list": {"batch_size": 100, "default_sort": "name"}}
    # Isolate business-data rendering: no live tiles or static exports in the offline baseline.
    spec["basemaps"] = []
    spec["static"] = {"enabled": False}
    write_json(spec_path, spec)
    changed = json.loads(json.dumps(spec))
    changed["title"] = spec["title"] + " (title-only edit)"
    changed_path = project / "map_spec_title_edit.json"
    write_json(changed_path, changed)
    inputs = []
    for layer in spec["layers"]:
        p = (project / layer["source"]["path"]).resolve()
        if p.suffix.lower() == ".csv":
            with p.open(encoding="utf-8-sig", newline="") as f:
                count = sum(1 for _ in csv.DictReader(f))
        else:
            count = len(read_json(p)["features"])
        inputs.append({"layer": layer["id"], "file": p.name, "bytes": p.stat().st_size,
                       "sha256": sha256(p), "features": count})
    return spec_path, changed_path, inputs


def command(args, log, timeout, profile=None):
    cmd = [sys.executable]
    if profile:
        cmd += ["-m", "cProfile", "-o", str(profile)]
    cmd += [str(CLI), *map(str, args)]
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["IMB_DISABLE_AUTO_UPDATE"] = "1"
    peak_rss = None
    timed_out = False
    with log.open("wb") as f:
        start = time.perf_counter()
        with subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT) as process:
            try:
                monitor = psutil.Process(process.pid) if psutil else None
            except psutil.Error:
                monitor = None
            deadline = start + timeout
            next_sample = start
            while process.poll() is None:
                now = time.perf_counter()
                if now >= deadline:
                    timed_out = True
                    process.kill()
                    process.wait()
                    break
                if monitor is not None and now >= next_sample:
                    try:
                        rss = monitor.memory_info().rss
                        for child in monitor.children(recursive=True):
                            try:
                                rss += child.memory_info().rss
                            except psutil.Error:
                                continue
                        peak_rss = max(peak_rss or 0, rss)
                    except psutil.Error:
                        pass
                    next_sample = now + RSS_INTERVAL
                try:
                    process.wait(timeout=min(deadline, next_sample if monitor else deadline) - now)
                except subprocess.TimeoutExpired:
                    continue
            status = "timeout" if timed_out else process.returncode
    return {"seconds": round(time.perf_counter()-start, 6), "exit": status,
            "log": log.name, "log_bytes": log.stat().st_size, "peak_sampled_rss_bytes": peak_rss}


def inspect_args(spec_path, dest):
    spec = read_json(spec_path)
    sources = [spec_path.parent / l["source"]["path"] for l in spec["layers"]]
    args = ["inspect", *sources, "--output", dest]
    if len(sources) == 1:
        src = spec["layers"][0]["source"]
        g = src.get("geometry", {})
        if src.get("crs"):
            args += ["--crs", src["crs"]]
        if g.get("type") == "lonlat":
            args += ["--x", g["x_field"], "--y", g["y_field"]]
    return args


def inspect_delivery(dist, inputs):
    report = read_json(dist / "build_report.json")
    expected_layers = {item["layer"]: item["features"] for item in inputs}
    observed_layers = {layer["id"]: layer["rendered_count"] for layer in report["layers"]}
    expected = sum(expected_layers.values())
    observed = report["performance"]["feature_count"]
    return {"expected_features": expected, "observed_features": observed,
            "expected_by_layer": expected_layers, "observed_by_layer": observed_layers,
            "count_matches": expected == observed and expected_layers == observed_layers,
            "html_bytes": (dist / "map.html").stat().st_size,
            "warnings": report.get("warnings", []), "performance": report["performance"]}


def inspect_output(inspection_path, log_path):
    log = log_path.read_text(encoding="utf-8")
    summary, separator, details = log.partition("\n\n{")
    try:
        duplicated = bool(separator) and json.loads("{" + details) == read_json(inspection_path)
    except json.JSONDecodeError:
        duplicated = False
    return {"inspection_file_bytes": inspection_path.stat().st_size,
            "normalized_summary_utf8_bytes": len(summary.encode("utf-8")) if duplicated else None,
            "normalized_json_stdout_utf8_bytes": len(("{" + details).encode("utf-8")) if duplicated else None,
            "stdout_json_matches_file": duplicated}


def medians(rows):
    result = {}
    for key in ("inspect", "build", "verify", "title_edit", "verify_edit"):
        attempts = [row[key] for row in rows if key in row]
        times = [attempt["seconds"] for attempt in attempts if attempt["exit"] == 0]
        result[key] = {"successful": len(times), "attempted": len(attempts),
                       "median_seconds": statistics.median(times) if times else None}
    return result


def run_case(case, out, repeat, timeout, profile):
    folder = out / case
    folder.mkdir()
    spec, edit, inputs = fixture(case, folder / "project")
    rows = []
    data = {"case": case, "inputs": inputs, "runs": rows}
    result_path = folder / "results.json"
    write_json(result_path, data)
    for i in range(1, repeat + 1):
        prefix = f"r{i:02d}"
        print(f"{case} {prefix}: inspect / build / verify / title-only rebuild", flush=True)
        dist = folder / f"dist-{prefix}"
        row = {"repeat": i}
        rows.append(row)
        inspection = folder / f"{prefix}-inspection.json"
        inspect_log = folder / f"{prefix}-inspect.log"
        row["inspect"] = command(inspect_args(spec, inspection), inspect_log, timeout)
        if row["inspect"]["exit"] == 0:
            row["inspect"].update(inspect_output(inspection, inspect_log))
        row["build"] = command(["build", "--spec", spec, "--out", dist],
                               folder / f"{prefix}-build.log", timeout)
        if row["build"]["exit"] == 0:
            row["delivery"] = inspect_delivery(dist, inputs)
            row["verify"] = command(["verify", "--dist", dist], folder / f"{prefix}-verify.log", timeout)
            row["title_edit"] = command(["build", "--spec", edit, "--out", dist],
                                        folder / f"{prefix}-title-edit.log", timeout)
            if row["title_edit"]["exit"] == 0:
                row["edited_delivery"] = inspect_delivery(dist, inputs)
                row["verify_edit"] = command(["verify", "--dist", dist],
                                              folder / f"{prefix}-verify-edit.log", timeout)
        required = ("inspect", "build", "verify", "title_edit", "verify_edit")
        row["pass"] = (all(row.get(key, {}).get("exit") == 0 for key in required)
                       and row.get("delivery", {}).get("count_matches", False)
                       and row.get("edited_delivery", {}).get("count_matches", False))
        data["medians"] = medians(rows)
        write_json(result_path, data)
        # Keep only the final measured delivery, but retain all measurements and logs.
        if i < repeat and row["pass"]:
            shutil.rmtree(dist)
    if profile:
        dest = folder / "profile-dist"
        p = folder / "build.prof"
        data["profile"] = command(["build", "--spec", spec, "--out", dest],
                                  folder / "profile-build.log", timeout, profile=p)
        if data["profile"]["exit"] == 0:
            import pstats
            with (folder / "profile.txt").open("w", encoding="utf-8") as f:
                stats = pstats.Stats(str(p), stream=f).strip_dirs()
                for key in ("cumulative", "tottime"):
                    stats.sort_stats(key).print_stats(35)
            if dest.exists():
                shutil.rmtree(dest)
        write_json(result_path, data)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New output directory")
    parser.add_argument("--cases", nargs="+", choices=tuple(CASES), default=list(STANDARD))
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=180, help="Per-subprocess seconds")
    parser.add_argument("--profile", nargs="*", choices=tuple(CASES), default=[])
    args = parser.parse_args()
    if args.repeat < 1 or args.timeout <= 0 or len(set(args.cases)) != len(args.cases):
        parser.error("positive repeat/timeout and unique cases are required")
    out = args.out.resolve()
    if out == ROOT or out in ROOT.parents:
        parser.error("output must be a new dedicated directory, not the repository or a parent")
    out.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(ROOT / "scripts"))
    metadata = {"schema": 1, "baseline_source_commit": BASELINE,
                "actual_commit": git("rev-parse", "HEAD"), "git_status": git("status", "--porcelain"),
                "python": sys.version, "executable": sys.executable, "platform": platform.platform(),
                "cpu": platform.processor(), "logical_cpus": os.cpu_count(), "packages": versions(),
                "cases": args.cases, "repeat": args.repeat, "timeout": args.timeout,
                "network_basemap": False, "static_figures": False,
                "method": "fresh subprocess per command; filesystem cache not cleared; title-only edit uses same dist",
                "rss_sample_interval_seconds": RSS_INTERVAL if psutil else None,
                "rss_method": "Maximum sampled sum of root and recursive descendants' RSS (Windows working set); shared pages may be counted twice.",
                "limitations": ["RSS can miss peaks between samples; unavailable samples are null.",
                                "Profile timings are separate and excluded from benchmark medians.",
                                "Tool output bytes are not Agent token counts."]}
    write_json(out / "environment.json", metadata)
    results = []
    for case in args.cases:
        try:
            result = run_case(case, out, args.repeat, args.timeout, case in args.profile)
            results.append({"case": case, "inputs": result["inputs"], "medians": result["medians"],
                            "all_pass": all(row["pass"] for row in result["runs"]),
                            "result_file": f"{case}/results.json"})
        except Exception as exc:
            results.append({"case": case, "all_pass": False, "error": repr(exc)})
            print(f"{case}: {exc}", file=sys.stderr, flush=True)
        write_json(out / "summary.json", {"environment": "environment.json", "cases": results})
    return 0 if all(r["all_pass"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
