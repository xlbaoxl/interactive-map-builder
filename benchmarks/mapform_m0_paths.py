"""Measure comparable production CLI paths and extract selected cProfile rows."""
from __future__ import annotations

import argparse
import pstats
import statistics
import sys
from pathlib import Path

from mapform_m0 import (
    ROOT, command, fixture, git, inspect_args, inspect_delivery, inspect_output, read_json, write_json,
)

HOTSPOTS = {
    "cli.py": {"<module>", "main"},
    "map_builder.py": {
        "<module>", "main", "_build_map_in_place", "_bundle_spec_sources", "_copy_run_inputs",
        "_prepare_layer", "_simplify_layer", "_json_value", "build_map", "verify_dist",
    },
    "inspect_data.py": {
        "inspect_inputs", "inspect_frame", "inspect_table", "infer_field_candidates",
        "_field_summaries", "_table_profiles",
    },
    "loaders.py": {"load_geodata", "load_source", "tabular_geometry"},
    "normalize.py": {"normalize_geodata", "_repair_geometry", "stable_feature_id"},
    "validate.py": {"validate_geometry", "validate_layer", "validate_geodata"},
    "style.py": {"resolve_layer_style"},
    "visual_defaults.py": {"resolve_visual_plan"},
    "geodataframe.py": {"iterfeatures", "to_json", "_to_geo"},
    "series.py": {"__iter__"},
    "frame.py": {"iterrows"},
    "geo.py": {"mapping"},
    "polygon.py": {"__geo_interface__"},
    "point.py": {"__geo_interface__"},
    "linear.py": {"get_coordinates"},
    "coordinates.py": {"get_coordinates"},
    "render_html.py": {"render_html", "_jsonable", "_compact_json", "_coerce_layers", "_script_text"},
    "encoder.py": {"iterencode"},
    "delivery.py": {"copy_unmanaged_files", "verify_delivery_manifest", "write_delivery_manifest", "sha256_file"},
    "report.py": {"sha256_file", "create_build_report", "verify_html"},
    "spec.py": {"load_spec", "validate_spec"},
    "spec_init.py": {"init_spec_from_inspection"},
    "shutil.py": {"copy2", "copyfile", "rmtree"},
    "<frozen importlib._bootstrap>": {"_find_and_load"},
}


def extract_profile(path):
    stats = pstats.Stats(str(path))
    rows = []
    for (file, line, function), (primitive, calls, own, total, callers) in stats.stats.items():
        basename = Path(file).name
        if function not in HOTSPOTS.get(basename, ()):
            continue
        rows.append({
            "file": basename, "line": line, "function": function, "calls": calls,
            "primitive_calls": primitive, "self_seconds": round(own, 6),
            "cumulative_seconds": round(total, 6),
            "callers": [{"file": Path(key[0]).name, "line": key[1], "function": key[2],
                         "calls": value[1], "cumulative_seconds": round(value[3], 6)}
                        for key, value in sorted(callers.items())],
        })
    rows.sort(key=lambda row: row["cumulative_seconds"], reverse=True)
    return {"total_seconds": round(stats.total_tt, 6), "functions": rows}


def run_trial(case_dir, repeat, spec, inputs, timeout):
    trial = case_dir / f"r{repeat:02d}"
    trial.mkdir()
    inspection = trial / "inspection.json"
    initialized = trial / "map_spec.json"
    original = inspect_args(spec, inspection)
    source = original[1]
    # Single CSV fixture, with explicit CRS and coordinate flags in both paths.
    original_flags = original[4:]
    assert original[2:4] == ["--output", inspection] and original_flags
    spec_flags = ["--template", "map-list", "--locale", "en-US", "--title", "MapForm M0 CLI path"]
    commands = {
        "run": ["run", source, *original_flags, *spec_flags, "--out", trial / "run"],
        "inspect": original,
        "init_spec": ["init-spec", inspection, *spec_flags, "--out", initialized],
        "build": ["build", "--spec", initialized, "--out", trial / "build"],
        "build_bundled": ["build", "--spec", initialized, "--out", trial / "build_bundled", "--bundle-sources"],
    }
    data = {"repeat": repeat, "steps": {}, "deliveries": {}}
    for name, args in commands.items():
        log = trial / f"{name}.log"
        step = command(args, log, timeout)
        data["steps"][name] = step
        if step["exit"] != 0:
            data["pass"] = False
            return data, commands
        if name == "inspect":
            step.update(inspect_output(inspection, log))

    for name in ("run", "build", "build_bundled"):
        dist = trial / name
        layer_id = read_json(dist / "map_spec.json")["primary_layer"]
        delivery = inspect_delivery(dist, [{**inputs[0], "layer": layer_id}])
        report = read_json(dist / "build_report.json")
        delivery["bundled"] = report["checks"]["portable_bundle"]
        delivery["expected_bundled"] = name != "build"
        delivery["source_hash_matches"] = report["layers"][0]["source"]["sha256"] == inputs[0]["sha256"]
        delivery["verify"] = command(["verify", "--dist", dist], trial / f"verify-{name}.log", timeout)
        delivery["report_file_bytes"] = (dist / "build_report.json").stat().st_size
        data["deliveries"][name] = delivery

    s = {name: step["seconds"] for name, step in data["steps"].items()}
    data["path_seconds"] = {"run": s["run"], "explicit": s["inspect"] + s["init_spec"] + s["build"],
                            "explicit_bundled": s["inspect"] + s["init_spec"] + s["build_bundled"]}
    data["pass"] = all(d["count_matches"] and d["source_hash_matches"]
                       and d["bundled"] == d["expected_bundled"] and d["verify"]["exit"] == 0
                       for d in data["deliveries"].values())
    return data, commands


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True, help="Standard mapform_m0.py output")
    parser.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.engine = args.engine.resolve()
    args.out.mkdir(parents=True)
    sys.path.insert(0, str(ROOT / "scripts"))
    result = {"actual_commit": git("rev-parse", "HEAD"), "cases": {}, "standard_build_profiles": {}}
    for case in ("csv-demo", "poi-10000"):
        case_dir = args.out / case
        case_dir.mkdir()
        spec, _, inputs = fixture(case, case_dir / "project")
        case_result = {"inputs": inputs, "trials": [], "profiles": {}}
        result["cases"][case] = case_result
        for repeat in range(4):
            print(f"{case} r{repeat:02d}: run / inspect-init-build / explicit bundled build", flush=True)
            row, commands = run_trial(case_dir, repeat, spec, inputs, args.timeout)
            case_result["trials"].append(row)
            write_json(args.out / "paths.json", result)
            if not row["pass"]:
                return 1
        measured = case_result["trials"][1:]
        case_result["median_seconds"] = {
            name: statistics.median(row["path_seconds"][name] for row in measured)
            for name in measured[0]["path_seconds"]
        }
        verify_args = ["verify", "--dist", case_dir / "r03" / "build"]
        profiles = {"verify": verify_args}
        if case == "poi-10000":
            profiles.update(run=[*commands["run"][:-1], case_dir / "profile-run"],
                            inspect=[*commands["inspect"][:3], case_dir / "profile-inspection.json",
                                     *commands["inspect"][4:]])
        for name, command_args in profiles.items():
            profile = case_dir / f"{name}.prof"
            step = command(command_args, case_dir / f"profile-{name}.log", args.timeout, profile)
            case_result["profiles"][name] = {"command": step}
            if step["exit"] == 0:
                case_result["profiles"][name].update(extract_profile(profile))
        write_json(args.out / "paths.json", result)

    for case in ("csv-demo", "poi-10000", "parcel-demo"):
        profile = args.engine / case / "build.prof"
        if profile.is_file():
            result["standard_build_profiles"][case] = extract_profile(profile)
    write_json(args.out / "paths.json", result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
