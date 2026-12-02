from __future__ import annotations

import json
import struct

import pytest

from mapcore.cli import main


pytestmark = pytest.mark.browser
pytest.importorskip("playwright.sync_api")


@pytest.mark.parametrize("template", ["map-list", "multilayer"])
def test_offline_verify_exercises_controls_and_captures_both_viewports(
    tmp_path, monkeypatch, capsys, template
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "points.csv").write_text(
        "id,name,x,y\n1,imb-verification-no-match-23f8e6b1,120,30\n2,River,120.1,30.1\n",
        encoding="utf-8",
    )
    spec = {
        "schema_version": "1.2", "template": template, "title": "Browser checks",
        "layers": [{
            "id": "places", "name": "Places", "id_field": "id", "label_field": "name",
            "search_fields": ["name"],
            "source": {
                "path": "points.csv", "crs": "EPSG:4326",
                "geometry": {"type": "lonlat", "x_field": "x", "y_field": "y"},
            },
        }],
        "basemaps": [], "static": {"enabled": False},
    }
    if template == "map-list":
        spec.update(primary_layer="places", list={"initial_search": "No initial matches"})
    (tmp_path / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    assert main(["build", "--spec", "spec.json", "--out", "dist"]) == 0
    capsys.readouterr()
    assert main(["verify", "--dist", "dist", "--browser", "--screenshots", "shots"]) == 0
    report = json.loads(capsys.readouterr().out)["browser"]
    assert report["status"] == "pass" and report["offline"]
    for name, size in [("desktop", (1280, 800)), ("narrow", (390, 844))]:
        viewport = report["viewports"][name]
        assert viewport["layer_counts"] == {"places": 2}
        assert viewport["search_and_clear"] and viewport["list_selection"]
        screenshot = (tmp_path / "shots" / (name + ".png")).read_bytes()
        assert screenshot.startswith(b"\x89PNG\r\n\x1a\n")
        assert struct.unpack(">II", screenshot[16:24]) == size


def test_run_and_edit_report_browser_verification(tmp_path, capsys):
    source = tmp_path / "places.csv"
    source.write_text("id,name,status,x,y\nA,North,open,118,39\nB,South,closed,119,40\n", encoding="utf-8")
    dist = tmp_path / "dist"
    assert main(["run", str(source), "--crs", "EPSG:4326", "--x", "x", "--y", "y",
                 "--filter-fields", "status", "--no-basemap", "--out", str(dist), "--browser"]) == 0
    assert json.loads(capsys.readouterr().out)["verification"]["browser"]["status"] == "pass"
    assert main(["edit", "--dist", str(dist), "--title", "Updated", "--browser"]) == 0
    revised = json.loads(capsys.readouterr().out)
    assert revised["feature_count"] == 2 and revised["verification"]["browser"]["status"] == "pass"
