import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, Point, Polygon

from mapcore import inspect_data
from mapcore.loaders import DataLoadError, load_geodata, load_source
from mapcore.normalize import normalize_geodata, stable_feature_id
from mapcore.spec_init import init_spec_from_inspection
from mapcore.style import resolve_layer_style
from mapcore.validate import ValidationError, validate_geodata


def test_inspection_keeps_encoding_and_only_proposes_complete_ids(tmp_path):
    path = tmp_path / "places.csv"
    table = pd.DataFrame({
        "district_id": [2, 2, 3], "fid": ["a", "b", "c"], "地名": ["北京"] * 3,
        "code": [" ", "a", "b"], "maybe_id": ["x", None, "y"],
        "parcel": ["a", " a ", "b"], "longitude": [116.4] * 3, "latitude": [39.8] * 3,
    })
    table.to_csv(path, encoding="gbk", index=False)
    inspection = inspect_data.inspect_inputs([str(path)], crs="EPSG:4326", encoding="gbk")
    layer = inspection["layers"][0]
    assert layer["candidates"]["id"] == ["fid"]
    # Legacy inspection documents could nominate an invalid ID first.
    layer["candidates"]["id"].insert(0, "district_id")
    spec = init_spec_from_inspection(inspection, spec_path=tmp_path / "map.json")
    assert spec["layers"][0]["id_field"] == "fid"
    source = spec["layers"][0]["source"]
    assert source["encoding"] == "gbk"
    assert load_source(source, base_dir=tmp_path)["地名"].tolist() == ["北京"] * 3
    layer["candidates"]["id"] = ["district_id"]
    spec = init_spec_from_inspection(inspection, spec_path=tmp_path / "map.json")
    assert "id_field" not in spec["layers"][0]


@pytest.mark.parametrize("geometry", [
    Point(39.8, 116.4), Point(370000, 4500000), Point(float("inf"), 2), Point(0, 0, float("inf")),
    LineString([(0, 0), (float("nan"), 1), (1, 2)]),
])
def test_bad_wgs84_coordinate_reports_affected_index(geometry):
    frame = gpd.GeoDataFrame({"feature_id": ["a"]}, geometry=[geometry], index=[42], crs=4326)
    normalized, _ = normalize_geodata(frame)
    with pytest.raises(ValidationError, match=r"42.*x_field/y_field"):
        validate_geodata(normalized)


def test_polygon_repair_keeps_faces_and_rejects_total_collapse():
    spike = Polygon([(0, 0), (2, 0), (2, 2), (1, 2), (1, 3), (1, 2), (0, 2), (0, 0)])
    collapsed = Polygon([(0, 0), (1, 0), (2, 0), (0, 0)])
    frame = gpd.GeoDataFrame(geometry=[spike, collapsed], crs=4326)
    normalized, report = normalize_geodata(frame)
    assert normalized.geometry.iat[0].geom_type == "Polygon"
    assert normalized.geometry.iat[0].area == 4
    assert report.repaired_geometry_indices == (0,)
    assert report.unrepairable_geometry_indices == (1,)
    with pytest.raises(ValidationError, match="empty geometry"):
        validate_geodata(normalized)


def test_colocated_ids_stable_under_reordering_and_reserve_explicit_ids():
    geom = Point(1, 1)
    base = stable_feature_id(geom)
    frame = gpd.GeoDataFrame(
        {"name": ["B", "reserved", "A"], "feature_id": [None, base, None]},
        geometry=[geom, geom, geom], crs=4326,
    )
    for data in (frame, frame.iloc[::-1]):
        result, _ = normalize_geodata(data)
        assert result.set_index("name").feature_id.to_dict() == {
            "reserved": base, "A": base + "_2", "B": base + "_3",
        }
        validate_geodata(result)
    explicit = frame.assign(feature_id=["same", "same", None])
    normalized, _ = normalize_geodata(explicit)
    with pytest.raises(ValidationError, match="duplicate ID"):
        validate_geodata(normalized)


@pytest.mark.parametrize("key", ["1", "1.0"])
def test_nullable_integer_class_accepts_canonical_and_legacy_keys(key):
    frame = gpd.GeoDataFrame({"feature_id": ["a", "b"], "category": [1, None]},
                             geometry=[Point(0, 1), Point(0, 0)], crs=4326)
    resolved, layer, _ = resolve_layer_style(frame, {"style": {
        "mode": "categorical", "color_field": "category", "categories": {key: "#abcdef"},
    }})
    validate_geodata(resolved, category_field="category", allowed_categories=layer["style"]["categories"])
    if key == "1.0":
        assert resolved.category.iat[0] == "1.0"


def test_multishape_selection_preserved_after_inspect(tmp_path):
    frame = gpd.GeoDataFrame({"name": ["北京"]}, geometry=[Point(116, 39)], crs=4326)
    archive = tmp_path / "combined.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        for directory in ("old", "new"):
            shape_dir = tmp_path / directory
            shape_dir.mkdir()
            frame.assign(edition=directory).to_file(shape_dir / "places.shp", encoding="gbk")
            for child in shape_dir.iterdir():
                bundle.write(child, directory + "/" + child.name)
    with pytest.raises(DataLoadError, match="multiple shapefiles"):
        load_geodata(archive, layer="places")
    inspection = inspect_data.inspect_inputs([str(archive)], layer="new/places.shp", encoding="gbk")
    source = init_spec_from_inspection(inspection, spec_path=tmp_path / "map.json")["layers"][0]["source"]
    assert (source["layer"], source["encoding"]) == ("new/places.shp", "gbk")
    loaded = load_source(source, base_dir=tmp_path)
    assert loaded.iloc[0]["name"] == "北京" and loaded.iloc[0]["edition"] == "new"


def test_table_coordinate_errors_report_all_bad_row_positions(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("x,y\n1,0\ntext,2\n3,inf\n", encoding="utf-8")
    with pytest.raises(DataLoadError, match=r"bad.csv.*3, 4"):
        inspect_data.inspect_inputs([str(path)], x_field="x", y_field="y", crs="EPSG:4326")


def test_csv_postcodes_retain_leading_zeros_and_nullable_numeric_codes(tmp_path):
    path = tmp_path / "labels.csv"
    path.write_text("zipCode,status_code,x,y\n01234,1.0,1,2\n12345,,3,4\n", encoding="utf-8")
    inspect = inspect_data.inspect_inputs([str(path)], x_field="x", y_field="y", crs="EPSG:4326")
    fields = {item["name"]: item for item in inspect["layers"][0]["fields"]}
    assert fields["zipCode"]["values"] == ["01234", "12345"]
    source = init_spec_from_inspection(inspect, spec_path=tmp_path / "map.json")["layers"][0]["source"]
    frame = load_source(source, base_dir=tmp_path)
    assert frame.zipCode.tolist() == ["01234", "12345"]
    assert frame.status_code.iat[0] == 1.0


@pytest.mark.parametrize("suffix", ["gpkg", "csv", "xlsx"])
def test_sampled_profile_preserves_total_and_avoids_unverified_roles(tmp_path, monkeypatch, suffix):
    path = tmp_path / ("sample." + suffix)
    table = pd.DataFrame({"parcel_id": ["a", "b", "a"], "kind": ["A", "B", "C"],
                          "x": [1, 2, 3], "y": [2, 3, 4]})
    options = {}
    if suffix == "gpkg":
        gpd.GeoDataFrame(table, geometry=gpd.points_from_xy(table.x, table.y), crs=4326).to_file(path)
    else:
        options = {"crs": "EPSG:4326", "x_field": "x", "y_field": "y"}
        if suffix == "csv":
            table.to_csv(path, index=False)
        else:
            table.to_excel(path, index=False)
    monkeypatch.setattr(inspect_data, "PROFILE_ROWS", 2)
    result = inspect_data.inspect_inputs([str(path)], **options)
    profile = result["layers"][0]
    assert (profile["sampled_feature_count"], profile["feature_count"]) == (2, 3)
    assert profile["vertex_count"] is None and profile["sample_vertex_count"] == 2
    assert not profile["candidates"]["id"]
    assert "kind" in profile["candidates"]["category"]
    spec = init_spec_from_inspection(result, spec_path=tmp_path / "map.json")
    assert "id_field" not in spec["layers"][0]
    assert "categories" not in spec["layers"][0]["style"]


def test_old_and_relocated_build_inspections_resolve_each_layer(tmp_path):
    delivered = tmp_path / "moved"
    delivered.mkdir()
    paths = ["data/a.geojson", "data/b.geojson"]
    (delivered / "data").mkdir()
    for path in paths:
        (delivered / path).touch()
    inspection = {"inputs": [{"path": path} for path in paths], "layers": [
        {"layer_id": name, "name": name, "crs": "EPSG:4326", "source": {"path": path}}
        for name, path in zip(["a", "b"], paths)
    ]}
    for generation in ("legacy", "current"):
        if generation == "current":
            inspection["path_base"] = "inspection"
            for i, record in enumerate(inspection["inputs"]):
                record["resolved_path"] = str(tmp_path / "previous" / record["path"])
                inspection["layers"][i]["source"]["input_index"] = i
        spec = init_spec_from_inspection(
            inspection, template="multilayer", spec_path=tmp_path / "map.json", inspection_dir=delivered,
        )
        assert [Path(layer["source"]["path"]).as_posix() for layer in spec["layers"]] == [
            "moved/data/a.geojson", "moved/data/b.geojson",
        ]
