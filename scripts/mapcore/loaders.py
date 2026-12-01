"""Input adapters for supported local vector and tabular formats."""

from __future__ import annotations

from importlib import import_module
import re
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Mapping, Optional, Union

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely import wkt

from .locales import merged_input_aliases
from .safe_zip import SafeZipError, extract_members, safe_member_path, validate_archive_resources

PathLike = Union[str, Path]


class DataLoadError(ValueError):
    """Raised when an input cannot be loaded without guessing its meaning."""


def csv_options(path: Path, encoding: Optional[str]) -> Dict[str, Any]:
    """Read identifier-like columns as text until their original spelling is checked."""

    codec = encoding or "utf-8-sig"
    names = pd.read_csv(path, encoding=codec, nrows=0).columns
    aliases = merged_input_aliases()
    tokens = aliases["id_tokens"] + aliases["code_tokens"]
    protected = {}
    for name in names:
        folded = re.sub(r"([a-z])([A-Z])", r"\1_\2", name).casefold()
        words = re.split(r"[\s_-]+", folded)
        if any(token in (words if token.isascii() else folded) for token in tokens):
            protected[name] = str
    return {"encoding": codec, "dtype": protected}


def restore_numeric_codes(table: pd.DataFrame, code_columns) -> pd.DataFrame:
    for column in code_columns:
        values = table[column]
        if values.dropna().str.strip().str.match(r"^[+-]?0\d").any():
            continue
        try:
            table[column] = pd.to_numeric(values)
        except (ValueError, TypeError):
            pass  # Nonnumeric codes retain their literal text.
    return table


def excel_engine(path: Path) -> str:
    """Resolve the optional Excel reader with an actionable installation error."""

    engine = "xlrd" if path.suffix.lower() == ".xls" else "openpyxl"
    try:
        import_module(engine)
    except ModuleNotFoundError as exc:
        if exc.name != engine:
            raise  # A broken reader/transitive dependency is not an absent extra.
        raise DataLoadError(
            f"Excel input {path.name!r} requires the optional {engine} reader. "
            'Install the excel extra from your installation source; from the Skill root run: '
            'python -m pip install ".[excel]".'
        ) from exc
    return engine


def _validate_zip_member(info: zipfile.ZipInfo) -> None:
    """Retain the historical loader error while using the shared ZIP guard."""

    try:
        safe_member_path(info)
    except SafeZipError as exc:
        raise DataLoadError(str(exc)) from exc


def _read_shapefile_zip(
    path: Path,
    *,
    encoding: Optional[str] = None,
    layer: Optional[str] = None,
) -> gpd.GeoDataFrame:
    try:
        archive = zipfile.ZipFile(str(path), "r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise DataLoadError("Invalid ZIP archive: {}".format(path)) from exc

    with archive:
        members = archive.infolist()
        try:
            validate_archive_resources(members)
        except SafeZipError as exc:
            raise DataLoadError(str(exc)) from exc
        for member in members:
            _validate_zip_member(member)
        shapefiles = sorted(
            (member for member in members if member.filename.lower().endswith(".shp")),
            key=lambda member: member.filename.casefold(),
        )
        if not shapefiles:
            raise DataLoadError("ZIP input contains no .shp file: {}".format(path))
        names = ", ".join(member.filename for member in shapefiles)
        if layer is not None:
            wanted = layer.replace("\\", "/").casefold()
            exact = [member for member in shapefiles if member.filename.casefold() == wanted]
            shapefiles = exact or [
                member for member in shapefiles
                if wanted in (PurePosixPath(member.filename).name.casefold(),
                              PurePosixPath(member.filename).stem.casefold())
            ]
            if not shapefiles:
                raise DataLoadError("Unknown Shapefile ZIP layer {!r}; choose from: {}".format(layer, names))
        if len(shapefiles) > 1:
            raise DataLoadError(
                "ZIP input contains multiple shapefiles; select a .shp path with --layer: {}".format(names)
            )

        with tempfile.TemporaryDirectory(prefix="interactive-map-shp-") as temp_dir:
            shp_member = shapefiles[0]
            shp_path_parts = PurePosixPath(shp_member.filename)
            stem = shp_path_parts.stem.casefold()
            parent = shp_path_parts.parent
            selected = []
            for member in members:
                safe = safe_member_path(member)
                if safe.parent == parent and (
                    safe.stem.casefold() == stem
                    or safe.name.casefold().startswith(stem + ".")
                ):
                    selected.append(member)
            try:
                extract_members(archive, Path(temp_dir), selected)
            except SafeZipError as exc:
                raise DataLoadError(str(exc)) from exc
            shp_path = Path(temp_dir).joinpath(*shp_path_parts.parts)
            kwargs: Dict[str, Any] = {}
            if encoding:
                kwargs["encoding"] = encoding
            kwargs["engine"] = "pyogrio"
            try:
                return gpd.read_file(str(shp_path), **kwargs)
            except Exception as exc:
                raise DataLoadError("Could not read shapefile ZIP: {}".format(path)) from exc


def tabular_geometry(
    frame: pd.DataFrame,
    *,
    source: Path,
    lon_field: Optional[str],
    lat_field: Optional[str],
    wkt_field: Optional[str],
    crs: Optional[Union[str, int]],
) -> gpd.GeoDataFrame:
    if crs is None:
        raise DataLoadError(
            "Tabular input requires an explicit source CRS; pass crs (for example, 'EPSG:4326')."
        )

    has_lonlat = lon_field is not None or lat_field is not None
    has_wkt = wkt_field is not None
    if has_lonlat and has_wkt:
        raise DataLoadError("Choose either lon_field/lat_field or wkt_field, not both.")
    if has_lonlat and not (lon_field and lat_field):
        raise DataLoadError("Both lon_field and lat_field are required for coordinate mapping.")
    if not has_lonlat and not has_wkt:
        raise DataLoadError(
            "CSV/Excel geometry must be explicit: pass lon_field and lat_field, or pass wkt_field."
        )

    required = [wkt_field] if has_wkt else [lon_field, lat_field]
    missing = [name for name in required if name not in frame.columns]
    if missing:
        raise DataLoadError(
            "Missing geometry field(s) in {}: {}".format(source, ", ".join(str(name) for name in missing))
        )

    if has_wkt:
        geometries = []
        failures = []
        assert wkt_field is not None
        for index, value in frame[wkt_field].items():
            if pd.isna(value) or not str(value).strip():
                geometries.append(None)
                continue
            try:
                geometries.append(wkt.loads(str(value)))
            except Exception:
                failures.append(index)
                geometries.append(None)
        if failures:
            preview = ", ".join(str(value) for value in failures[:10])
            raise DataLoadError("Invalid WKT at row index(es): {}".format(preview))
        geometry = gpd.GeoSeries(geometries, index=frame.index, crs=crs)
    else:
        assert lon_field is not None and lat_field is not None
        longitude = pd.to_numeric(frame[lon_field], errors="coerce")
        latitude = pd.to_numeric(frame[lat_field], errors="coerce")
        invalid = ~(np.isfinite(longitude) & np.isfinite(latitude))
        if invalid.any():
            positions = np.flatnonzero(invalid.to_numpy())
            rows = ", ".join(str(position + 2) for position in positions[:10])
            raise DataLoadError(
                "{}: {} and {} must contain finite numeric coordinates. "
                "Invalid table row(s), counting the header as row 1: {}".format(
                    source.name, lon_field, lat_field, rows
                )
            )
        geometry = gpd.points_from_xy(longitude, latitude, crs=crs)

    return gpd.GeoDataFrame(frame.copy(), geometry=geometry, crs=crs)


def load_geodata(
    path: PathLike,
    *,
    layer: Optional[str] = None,
    lon_field: Optional[str] = None,
    lat_field: Optional[str] = None,
    wkt_field: Optional[str] = None,
    crs: Optional[Union[str, int]] = None,
    encoding: Optional[str] = None,
    sheet_name: Union[str, int] = 0,
) -> gpd.GeoDataFrame:
    """Load a supported local input without inferring tabular geometry or CRS.

    GeoJSON, GeoPackage and Shapefile ZIP inputs retain their declared CRS.
    CSV and Excel inputs require an explicit geometry mapping and source CRS.
    """

    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise DataLoadError("Input does not exist or is not a file: {}".format(source))

    suffix = source.suffix.lower()
    if suffix in {".geojson", ".json", ".gpkg"}:
        if any(value is not None for value in (lon_field, lat_field, wkt_field)):
            raise DataLoadError("Geometry field mappings apply only to CSV and Excel inputs.")
        kwargs: Dict[str, Any] = {}
        if layer is not None:
            kwargs["layer"] = layer
        kwargs["engine"] = "pyogrio"
        try:
            frame = gpd.read_file(str(source), **kwargs)
        except Exception as exc:
            raise DataLoadError("Could not read vector input: {}".format(source)) from exc
    elif suffix == ".zip":
        frame = _read_shapefile_zip(source, encoding=encoding, layer=layer)
    elif suffix == ".csv":
        if layer is not None:
            raise DataLoadError("layer is not supported for CSV inputs.")
        try:
            options = csv_options(source, encoding)
            table = restore_numeric_codes(pd.read_csv(source, **options), options["dtype"])
        except UnicodeDecodeError as exc:
            raise DataLoadError(
                "Could not decode CSV input as UTF-8. Specify an explicit encoding."
            ) from exc
        except Exception as exc:
            raise DataLoadError("Could not read CSV input: {}".format(source)) from exc
        frame = tabular_geometry(
            table,
            source=source,
            lon_field=lon_field,
            lat_field=lat_field,
            wkt_field=wkt_field,
            crs=crs,
        )
    elif suffix in {".xlsx", ".xls"}:
        if layer is not None:
            raise DataLoadError("layer is not supported for Excel inputs.")
        engine = excel_engine(source)
        try:
            table = pd.read_excel(str(source), sheet_name=sheet_name, engine=engine)
        except Exception as exc:
            raise DataLoadError("Could not read Excel input: {}".format(source)) from exc
        frame = tabular_geometry(
            table,
            source=source,
            lon_field=lon_field,
            lat_field=lat_field,
            wkt_field=wkt_field,
            crs=crs,
        )
    else:
        raise DataLoadError(
            "Unsupported input format {!r}; use GeoJSON, GeoPackage, Shapefile ZIP, CSV, or Excel.".format(
                suffix or "<none>"
            )
        )

    if not isinstance(frame, gpd.GeoDataFrame):
        frame = gpd.GeoDataFrame(frame)
    return frame


# A concise alias for callers that model the full pipeline as input -> normalize.
load_input = load_geodata


def load_source(
    source: Union[PathLike, Mapping[str, Any]],
    *,
    base_dir: Optional[PathLike] = None,
) -> gpd.GeoDataFrame:
    """Load a path or a map-spec-style source mapping.

    Supported mapping keys mirror :func:`load_geodata`. Relative paths are
    resolved against ``base_dir`` (normally the directory containing the
    map specification).
    """

    if isinstance(source, (str, Path)):
        source_path = Path(source)
        options: Dict[str, Any] = {}
    elif isinstance(source, Mapping):
        options = dict(source)
        source_path_value = options.pop("path", None)
        if source_path_value is None:
            raise DataLoadError("Source mapping requires a 'path' field.")
        source_path = Path(str(source_path_value))
        if "sheet" in options:
            options.setdefault("sheet_name", options.pop("sheet"))
        geometry = options.pop("geometry", None)
        if geometry is not None:
            if not isinstance(geometry, Mapping):
                raise DataLoadError("source.geometry must be a mapping.")
            geometry_options = dict(geometry)
            geometry_type = str(geometry_options.pop("type", "")).lower()
            if geometry_type == "lonlat":
                options.setdefault(
                    "lon_field",
                    geometry_options.pop("x_field", None),
                )
                options.setdefault(
                    "lat_field",
                    geometry_options.pop("y_field", None),
                )
            elif geometry_type == "wkt":
                options.setdefault(
                    "wkt_field",
                    geometry_options.pop("wkt_field", None),
                )
            else:
                raise DataLoadError(
                    "source.geometry.type must be 'lonlat' or 'wkt'."
                )
            if geometry_options:
                raise DataLoadError(
                    "Unknown source.geometry option(s): {}".format(
                        ", ".join(sorted(geometry_options))
                    )
                )
    else:
        raise TypeError("source must be a path or mapping")

    if not source_path.is_absolute() and base_dir is not None:
        source_path = Path(base_dir).expanduser().resolve() / source_path
    try:
        return load_geodata(source_path, **options)
    except TypeError as exc:
        raise DataLoadError("Unknown source option: {}".format(exc)) from exc
