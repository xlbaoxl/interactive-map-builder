from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import geopandas as gpd
import matplotlib.pyplot as plt
import pytest
from shapely.geometry import Point

from mapcore import render_figure
from mapcore.render_figure import OUTPUT_NAMES, render_static_figures


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "assets" / "examples" / "multilayer"


def _png_size(path: Path) -> tuple:
    payload = path.read_bytes()
    assert payload.startswith(b"\x89PNG\r\n\x1a\n")
    return struct.unpack(">II", payload[16:24])


def _example_layers() -> dict:
    return {
        "neighborhoods": gpd.read_file(EXAMPLE / "neighborhoods.geojson"),
        "bike_routes": gpd.read_file(EXAMPLE / "bike_routes.geojson"),
        "subway_stations": gpd.read_file(EXAMPLE / "subway_stations.geojson"),
    }


def test_render_static_bundle_has_fixed_names_dimensions_and_signatures(tmp_path: Path) -> None:
    spec = json.loads((EXAMPLE / "map_spec.json").read_text(encoding="utf-8"))

    outputs = render_static_figures(_example_layers(), spec, tmp_path)

    assert {key: path.name for key, path in outputs.items()} == OUTPUT_NAMES
    assert _png_size(outputs["slide_png"]) == (1920, 1080)
    assert _png_size(outputs["paper_png"]) == (2160, 1620)
    assert outputs["paper_svg"].read_text(encoding="utf-8").lstrip().startswith("<?xml")
    assert "<svg" in outputs["paper_svg"].read_text(encoding="utf-8")[:1000]
    assert outputs["paper_pdf"].read_bytes().startswith(b"%PDF-")
    assert all(path.stat().st_size > 1000 for path in outputs.values())
    assert outputs.font_report["font"]
    assert "cjk_font_found" in outputs.font_report


def test_renderer_requires_crs_and_required_layers(tmp_path: Path) -> None:
    layers = _example_layers()
    stations = layers["subway_stations"]
    no_crs = gpd.GeoDataFrame(
        stations.drop(columns=stations.geometry.name),
        geometry=list(stations.geometry),
        crs=None,
    )

    with pytest.raises(ValueError, match="no CRS"):
        render_static_figures({"subway_stations": no_crs}, {"layers": []}, tmp_path)

    spec = json.loads((EXAMPLE / "map_spec.json").read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="required layer"):
        render_static_figures(
            {"subway_stations": layers["subway_stations"]},
            spec,
            tmp_path,
        )


def test_renderer_accepts_color_field_string_categories(tmp_path: Path) -> None:
    layer = _example_layers()["bike_routes"]
    spec = {
        "title": "Categorical lines",
        "layers": [
            {
                "id": "bike_routes",
                "name": "Bike routes",
                "required": True,
                "style": {
                    "color_field": "facility_class",
                    "categories": {
                        "I": "#087f8c",
                        "II": "#3a8d5d",
                        "III": "#c47a2c",
                    },
                },
            }
        ],
        "static": {"source_note": "Synthetic test"},
    }

    outputs = render_static_figures({"bike_routes": layer}, spec, tmp_path)

    assert outputs["paper_pdf"].exists()
    assert outputs["slide_png"].exists()


def test_static_presets_control_generated_files(tmp_path: Path) -> None:
    spec = json.loads((EXAMPLE / "map_spec.json").read_text(encoding="utf-8"))
    spec["static"]["presets"] = ["paper"]
    outputs = render_static_figures(_example_layers(), spec, tmp_path)
    assert set(outputs) == {"paper_png", "paper_svg", "paper_pdf"}
    assert not (tmp_path / "map_slide_16x9.png").exists()


def test_category_labels_in_data_and_outside_legend(monkeypatch) -> None:
    values = ["公园", "B", "C", "D", "E", "F", None]
    frame = gpd.GeoDataFrame(
        {"kind": values}, geometry=[Point(i, 0) for i in range(len(values))], crs=4326
    )
    layer = {"name": "Places", "style": {"color_field": "kind", "missing_label": "No data"}}
    ordered = [("places", frame, layer)]
    spec = {"locale": "en-US", "static": {"north_arrow": False}}
    monkeypatch.setattr(render_figure, "_CJK_FONTS", ("Unavailable test font",))
    report = render_figure._configure_fonts(spec, ordered)
    assert report["cjk_text_detected"] and report["warning"]
    # The layout check can run on machines without a CJK font.
    frame.loc[0, "kind"] = "A"
    figure = render_figure._render_canvas(ordered, spec, "EPSG:3857", (7.2, 5.4), {})
    try:
        axis = figure.axes[0]
        legend = axis.get_legend()
        assert [entry.get_text() for entry in legend.get_texts()] == ["A", *values[1:-1], "No data"]
        renderer = figure.canvas.get_renderer()
        assert legend.get_window_extent(renderer).x0 > axis.get_window_extent(renderer).x1
    finally:
        plt.close(figure)


def test_web_mercator_scale_bar_matches_ground_distance_at_sixty_degrees() -> None:
    figure, axis = plt.subplots()
    try:
        centre = 6378137.0 * math.asinh(math.tan(math.radians(60)))
        axis.set_xlim(0, 10000)
        axis.set_ylim(centre - 5000, centre + 5000)
        render_figure._add_scale_bar(axis, "EPSG:3857")
        left, right = axis.lines[0].get_xdata()
        assert (right - left) * 0.5 == pytest.approx(500)
        assert axis.texts[0].get_text() == "≈ 500 m"
    finally:
        plt.close(figure)
