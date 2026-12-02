"""Measure M1-A CLI checks separately from the Agent workflow."""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

from mapform_m0 import ROOT, fixture, inspect_args, read_json, sha256, versions, write_json

GIS_MODULES = {"geopandas", "pandas", "shapely", "numpy", "pyogrio", "pyproj"}


def invoke(repo, *args, importtime=False):
    flags = ["-X", "importtime"] if importtime else []
    start = time.perf_counter()
    result = subprocess.run([sys.executable, *flags, str(repo / "scripts/cli.py"), *map(str, args)],
                            cwd=repo, capture_output=True, timeout=120,
                            env={**os.environ, "PYTHONIOENCODING": "utf-8", "IMB_DISABLE_AUTO_UPDATE": "1"})
    seconds = time.perf_counter() - start
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
    return seconds, result.stdout, result.stderr


def verify_trials(repos, dist):
    timings = {name: [] for name in repos}
    for i in range(5):
        order = list(repos) if i % 2 == 0 else list(reversed(repos))
        for name in order:
            seconds, output, _ = invoke(repos[name], "verify", "--dist", dist)
            assert json.loads(output)["status"] == "pass"
            timings[name].append(round(seconds, 6))
    result = {}
    for name, repo in repos.items():
        _, output, imports = invoke(repo, "verify", "--dist", dist, importtime=True)
        assert json.loads(output)["status"] == "pass"
        modules = {line.rsplit("|", 1)[-1].strip().split(".", 1)[0]
                   for line in imports.decode("utf-8", errors="replace").splitlines()
                   if line.startswith("import time:")}
        result[name] = {"seconds": timings[name], "median_seconds": statistics.median(timings[name]),
                        "imported_gis_modules": sorted(modules & GIS_MODULES),
                        "imported_builder": "mapcore.map_builder" in imports.decode("utf-8", errors="replace")}
    assert not result["candidate"]["imported_gis_modules"] and not result["candidate"]["imported_builder"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True)
    sys.path.insert(0, str(ROOT / "scripts"))
    repos = {"baseline": args.baseline.resolve(), "candidate": ROOT}
    data = {"python": platform.python_version(), "packages": versions(),
            "commits": {name: subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
                        for name, repo in repos.items()}, "cases": {}}
    for case in ("csv-demo", "multilayer-demo", "poi-10000"):
        target = out / case
        target.mkdir()
        spec, _, inputs = fixture(case, target / "project")
        expected = {layer["layer"]: layer["features"] for layer in inputs}
        measured = {"inputs": inputs, "builds": {}}
        for name, repo in repos.items():
            dist = target / name
            seconds, output, _ = invoke(repo, "build", "--spec", spec, "--out", dist)
            report = read_json(dist / "build_report.json")
            counts = {layer["id"]: layer["rendered_count"] for layer in report["layers"]}
            assert expected == counts and report["status"] == "pass"
            measured["builds"][name] = {"seconds": seconds, "features": counts,
                                         "html_bytes": (dist / "map.html").stat().st_size,
                                         "html_sha256": sha256(dist / "map.html"),
                                         "cli_stdout_bytes": len(output)}
        measured["html_byte_identical"] = (measured["builds"]["baseline"]["html_sha256"]
                                          == measured["builds"]["candidate"]["html_sha256"])
        if case in {"csv-demo", "poi-10000"}:
            measured["verify"] = verify_trials(repos, target / "candidate")
        if case in {"multilayer-demo", "poi-10000"}:
            detail = target / "inspection.json"
            cmd = inspect_args(spec, detail)
            _, full, _ = invoke(repos["baseline"], *cmd)
            baseline_details = read_json(detail)
            _, summary, _ = invoke(ROOT, *cmd, "--summary-only")
            compact = json.loads(summary)
            assert Path(compact["report"]) == detail and baseline_details == read_json(detail)
            inspected = {layer["layer_id"]: layer["feature_count"] for layer in baseline_details["layers"]}
            assert {layer["layer_id"]: layer["feature_count"] for layer in compact["layers"]} == inspected
            assert sorted(inspected.values()) == sorted(expected.values())
            measured["inspect"] = {"baseline_stdout_bytes": len(full), "candidate_stdout_bytes": len(summary),
                                   "detailed_report_bytes": detail.stat().st_size,
                                   "detailed_report_equal": True, "summary_status": compact["status"]}
        data["cases"][case] = measured
        write_json(out / "results.json", data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
