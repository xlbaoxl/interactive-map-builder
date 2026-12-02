from __future__ import annotations

import json
from pathlib import Path

import pytest

from mapcore.cli import main
from mapcore.verification import verify_dist

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "assets/examples/csv-points/places.csv"


def run_args(dist):
    return ["run", str(CSV), "--crs", "EPSG:4326", "--x", "longitude", "--y", "latitude",
            "--id-field", "place_id", "--label-field", "name", "--search-fields", "name",
            "--filter-fields", "status", "--no-basemap", "--title", "Service locations", "--out", str(dist)]


def spec_for(dist):
    return json.loads((dist / "map_spec.json").read_text(encoding="utf-8"))


def test_explicit_run_and_title_edit_preserve_delivery(tmp_path, monkeypatch, capsys):
    dist = tmp_path / "dist"
    monkeypatch.setenv("IMB_DISABLE_AUTO_UPDATE", "1")
    assert main(run_args(dist) + ["--preflight"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["feature_count"] == 6 and result["preflight"]["status"] == "disabled"
    assert result["verification"] == {
        "files": {"status": "pass", "verified_outputs": 7}, "browser": {"status": "not_requested"},
    }
    assert Path(result["map"]) == dist / "map.html"
    original = spec_for(dist)
    layer = original["layers"][0]
    assert original["basemaps"] == [] and not original.get("static", {}).get("enabled")
    assert layer["id_field"] == "place_id" and layer["label_field"] == "name"
    assert layer["search_fields"] == ["name"] and layer["filter_fields"] == ["status"]
    bundled = dist / layer["source"]["path"]
    assert bundled.read_bytes() == CSV.read_bytes()
    (dist / "notes.txt").write_text("keep", encoding="utf-8")

    assert main(["edit", "--dist", str(dist), "--title", "Revised"]) == 0
    assert json.loads(capsys.readouterr().out)["feature_count"] == 6
    assert spec_for(dist) == {**original, "title": "Revised"}
    assert bundled.read_bytes() == CSV.read_bytes()
    assert (dist / "notes.txt").read_text(encoding="utf-8") == "keep"
    assert verify_dist(dist)["status"] == "pass"


@pytest.mark.parametrize(("flag", "value", "message"), [
    ("--id-field", "missing", "Unknown field"),
    ("--search-fields", "missing", "Unknown field"),
    ("--crs", "EPSG:99999999", "CRS"),
])
def test_run_rejects_explicit_bad_choices(tmp_path, capsys, flag, value, message):
    dist = tmp_path / "dist"
    args = run_args(dist)
    args[args.index(flag) + 1] = value
    assert main(args) == 2
    assert message in capsys.readouterr().err
    assert not dist.exists()


def test_compact_inspection_writes_details_and_reports_blocker(tmp_path, capsys):
    inspection = tmp_path / "inspection.json"
    assert main(["inspect", str(CSV), "--output", str(inspection), "--summary-only"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["status"] == "needs_confirmation" and summary["report"] == str(inspection)
    layer = summary["layers"][0]
    assert layer["feature_count"] == 6 and layer["crs"] is None and layer["candidates"]["longitude"]
    assert any("CRS" in issue for issue in layer["blocking_issues"])
    assert "fields" in json.loads(inspection.read_text(encoding="utf-8"))["layers"][0]
    assert "fields" not in layer


def test_edit_unbundled_source_is_rebuilt_only_when_it_matches(tmp_path, capsys):
    source = tmp_path / "places.csv"
    source.write_bytes(CSV.read_bytes())
    dist = tmp_path / "dist"
    assert main(["run", str(source), "--crs", "EPSG:4326", "--x", "longitude", "--y", "latitude",
                 "--out", str(tmp_path / "initial")]) == 0
    spec = spec_for(tmp_path / "initial")
    spec["layers"][0]["source"]["path"] = source.name
    spec_path = tmp_path / "project.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    assert main(["build", "--spec", str(spec_path), "--out", str(dist)]) == 0
    capsys.readouterr()
    assert main(["edit", "--dist", str(dist), "--title", "Revised"]) == 0
    assert spec_for(dist)["layers"][0]["source"]["path"] == "../places.csv"
    assert not (dist / "data").exists()
    before = (dist / "map.html").read_bytes()
    source.write_text(source.read_text(encoding="utf-8").replace("91", "92"), encoding="utf-8")
    assert main(["edit", "--dist", str(dist), "--title", "Third title"]) == 2
    assert "Source data changed" in capsys.readouterr().err
    source.unlink()
    assert main(["edit", "--dist", str(dist), "--title", "Third title"]) == 2
    assert "missing" in capsys.readouterr().err
    assert (dist / "map.html").read_bytes() == before
    assert verify_dist(dist)["status"] == "pass"


def test_browser_unavailable_reports_committed_map(tmp_path, monkeypatch, capsys):
    from mapcore import browser_verify

    def unavailable(*args):
        raise browser_verify.BrowserUnavailable("Chromium is missing")

    monkeypatch.setattr(browser_verify, "verify_browser", unavailable)
    dist = tmp_path / "dist"
    assert main(run_args(dist) + ["--browser"]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "fail" and result["delivery"] == "committed"
    assert result["verification"]["files"]["status"] == "pass"
    assert result["verification"]["browser"] == {"status": "unavailable", "error": "Chromium is missing"}
    assert verify_dist(dist)["status"] == "pass"
