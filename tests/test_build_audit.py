"""Regression cases for reusable inspections, transactional delivery and payload size."""

import json
import re
import shutil
from pathlib import Path

import geopandas as gpd
from shapely.geometry import LineString

from mapcore import map_builder
from mapcore.spec import current_schema_version


def project(root, *, constant=True):
    root.mkdir()
    (root / "points.csv").write_text("lat,lon,score,name\n20,80,7,One\n21,81,7,Two\n", encoding="utf-8")
    layer = {
        "id": "points", "name": "Places", "label_field": "name",
        "source": {"path": "points.csv", "crs": "EPSG:4326",
                   "geometry": {"type": "lonlat", "x_field": "lon", "y_field": "lat"}},
    }
    if constant:
        layer["style"] = {"mode": "graduated", "field": "score", "classes": 4}
    spec = {"schema_version": current_schema_version(), "template": "map-list", "title": "Places",
            "primary_layer": "points", "layers": [layer]}
    path = root / "map_spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    return path


def test_constant_and_legacy_single_class_bundles_can_be_rebuilt(tmp_path):
    source = project(tmp_path / "original")
    first = tmp_path / "first"
    report = map_builder.build_map(source, first, bundle_sources=True)["report"]
    assert report["layers"][0]["style"]["resolved_classes"] == 1
    moved = tmp_path / "moved"
    first.rename(moved)
    shutil.rmtree(source.parent)
    html = (moved / "map.html").read_text(encoding="utf-8")
    match = re.search(r'<script id="imb-data" type="application/json">(.*?)</script>', html, re.S)
    payload = json.loads(match[1])
    assert "records" not in payload["layers"][0]
    assert "landing" not in payload["catalog"] and "demo" not in payload["catalog"]
    assert payload["layers"][0]["feature_collection"]["features"][0]["properties"]["score"] == 7
    saved = json.loads((moved / "map_spec.json").read_text(encoding="utf-8"))
    style = saved["layers"][0]["style"]
    assert style["field"] == "score" and style["classes"] == 4 and "color_field" not in style
    output = tmp_path / "from-inspection.json"
    assert map_builder.main(["init-spec", str(moved / "inspection.json"), "--out", str(output)]) == 0
    assert (output.parent / json.loads(output.read_text())["layers"][0]["source"]["path"]).is_file()
    target = tmp_path / "rebuilt"
    assert map_builder.build_map(moved / "map_spec.json", target)["report"]["status"] == "pass"

    style.update(method="quantile", classes=1, color_field="__imb_class", categories={"low": "#333333"},
                 breaks=[6.5, 7.5], colors=["#333333"])
    (moved / "map_spec.json").write_text(json.dumps(saved), encoding="utf-8")
    assert map_builder.build_map(moved / "map_spec.json", target)["report"]["status"] == "pass"


def test_dirty_manifest_drops_only_previously_managed_data(tmp_path):
    source = project(tmp_path / "original")
    dist = tmp_path / "dist"
    map_builder.build_map(source, dist, bundle_sources=True)
    (dist / "map.html").write_text("locally annotated")
    note = dist / "data" / "notes.txt"
    note.write_text("keep me")
    map_builder.build_map(source, dist)
    assert not (dist / "data" / "points.csv").exists()
    assert note.read_text() == "keep me"
    manifest = json.loads((dist / "DELIVERY_MANIFEST.json").read_text())
    assert "data/notes.txt" not in {entry["path"] for entry in manifest["files"]}


def test_failed_run_leaves_entire_previous_delivery_intact(tmp_path):
    source = project(tmp_path / "original")
    dist = tmp_path / "dist"
    map_builder.build_map(source, dist, bundle_sources=True)
    before = {p.relative_to(dist): p.read_bytes() for p in dist.rglob("*") if p.is_file()}
    bad = tmp_path / "bad.csv"
    bad.write_text("lon,lat,name\n80,91,Bad\n")
    assert map_builder.main(["run", str(bad), "--x", "lon", "--y", "lat", "--crs", "EPSG:4326",
                             "--out", str(dist)]) == 2
    assert before == {p.relative_to(dist): p.read_bytes() for p in dist.rglob("*") if p.is_file()}


def test_unchanged_rebuild_reuses_verified_field_profile(tmp_path, monkeypatch):
    source = project(tmp_path / "original")
    dist = tmp_path / "dist"
    map_builder.build_map(source, dist)
    def unexpected(*args, **kwargs):
        raise AssertionError("Repeated field profiling for the same source bytes and mapping")
    monkeypatch.setattr(map_builder, "inspect_frame", unexpected)
    assert map_builder.build_map(source, dist)["report"]["status"] == "pass"


def test_local_metre_tolerance_at_dateline_and_high_latitude():
    frame = gpd.GeoDataFrame(geometry=[LineString([(179.98, 70), (179.99, 70.00001), (-179.98, 70)])],
                             crs="EPSG:4326")
    result, tolerance = map_builder._simplify_layer(frame, "light")
    assert 0 < tolerance < 1
    assert result.is_valid.all() and result.crs == frame.crs
