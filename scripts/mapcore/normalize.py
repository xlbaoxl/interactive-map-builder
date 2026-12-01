"""Deterministic geometry and identifier normalization."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import MultiLineString, MultiPoint, MultiPolygon
from shapely.geometry.base import BaseGeometry


@dataclass(frozen=True)
class NormalizationReport:
    """Auditable facts recorded while normalizing one layer."""

    source_crs: str
    target_crs: str
    input_count: int
    output_count: int
    repaired_geometry_indices: Tuple[Any, ...]
    unrepairable_geometry_indices: Tuple[Any, ...]
    empty_geometry_indices: Tuple[Any, ...]
    generated_id_indices: Tuple[Any, ...]
    id_field: str

    @property
    def repaired_count(self) -> int:
        return len(self.repaired_geometry_indices)

    @property
    def generated_id_count(self) -> int:
        return len(self.generated_id_indices)

    def to_dict(self) -> Dict[str, Any]:
        result = asdict(self)
        for key, value in list(result.items()):
            if key.endswith("_indices"):
                result[key] = list(value)
        result["repaired_count"] = self.repaired_count
        result["generated_id_count"] = self.generated_id_count
        return result


def _json_value(value: Any) -> Any:
    if value is None or (not isinstance(value, (list, dict)) and pd.isna(value)):
        return None
    if hasattr(value, "item"):
        try:
            return value.item()
        except (TypeError, ValueError):
            pass
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _canonical_geometry_hex(geometry: Optional[BaseGeometry]) -> Optional[str]:
    if geometry is None:
        return None
    normalized = shapely.normalize(geometry)
    return shapely.to_wkb(normalized, hex=True, byte_order=1, include_srid=False)


def stable_feature_id(
    geometry: Optional[BaseGeometry],
    properties: Optional[Mapping[str, Any]] = None,
    *,
    prefix: str = "feature",
) -> str:
    """Create a deterministic ID from canonical geometry and selected fields."""

    payload = {
        "geometry_wkb": _canonical_geometry_hex(geometry),
        "properties": {
            str(key): _json_value(value)
            for key, value in sorted((properties or {}).items(), key=lambda item: str(item[0]))
        },
    }
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return "{}_{}".format(prefix, hashlib.sha256(serialized).hexdigest()[:24])


def _repair_geometry(geometry: Optional[BaseGeometry]) -> Optional[BaseGeometry]:
    if geometry is None or geometry.is_empty or geometry.is_valid:
        return geometry
    if not np.isfinite(shapely.get_coordinates(geometry)).all():
        return geometry  # Preserve invalid coordinates for the validation diagnostic.
    result = shapely.make_valid(geometry)
    family = geometry.geom_type.removeprefix("Multi")
    multi_type = {"Point": MultiPoint, "LineString": MultiLineString, "Polygon": MultiPolygon}.get(family)
    if multi_type is None or result.geom_type in (family, "Multi" + family):
        return result

    # make_valid may yield both surviving faces and collapsed edges. Only
    # components of the source dimension can represent this input feature.
    parts = []
    pending = [result]
    while pending:
        part = pending.pop()
        if part.geom_type == family and not part.is_empty:
            parts.append(part)
        elif hasattr(part, "geoms"):
            pending.extend(reversed(part.geoms))
    return parts[0] if len(parts) == 1 else multi_type(parts)


def normalize_geodata(
    frame: gpd.GeoDataFrame,
    *,
    id_field: str = "feature_id",
    id_attributes: Optional[Sequence[str]] = None,
    target_crs: str = "EPSG:4326",
    repair_invalid: bool = True,
    id_prefix: str = "feature",
) -> Tuple[gpd.GeoDataFrame, NormalizationReport]:
    """Normalize CRS/geometries and fill missing IDs deterministically.

    This function never guesses a missing CRS and never drops a record.
    Remaining empty or invalid geometries are recorded for the validation
    stage, where they cause a build-stopping error.
    """

    if not isinstance(frame, gpd.GeoDataFrame):
        raise TypeError("frame must be a GeoDataFrame")
    if frame.crs is None:
        raise ValueError("Input CRS is missing; provide the source CRS explicitly.")
    if not id_field or not isinstance(id_field, str):
        raise ValueError("id_field must be a non-empty string")

    attributes = tuple(id_attributes or ())
    missing_attributes = [field for field in attributes if field not in frame.columns]
    if missing_attributes:
        raise ValueError(
            "ID attribute field(s) not found: {}".format(", ".join(missing_attributes))
        )

    source_crs = frame.crs.to_string()
    try:
        normalized = frame.to_crs(target_crs).copy()
    except Exception as exc:
        raise ValueError(
            "Could not transform CRS from {} to {}.".format(source_crs, target_crs)
        ) from exc

    repaired: List[Any] = []
    unrepairable: List[Any] = []
    geometries = normalized.geometry.array
    invalid_positions = np.flatnonzero(~shapely.is_missing(geometries) & ~shapely.is_valid(geometries))
    if repair_invalid and invalid_positions.size:
        values = normalized.geometry.to_numpy().copy()
        for pos in invalid_positions:
            try:
                result = _repair_geometry(values[pos])
            except Exception:
                result = values[pos]
            if result is not None and not result.is_empty and result.is_valid:
                repaired.append(normalized.index[pos])
            else:
                unrepairable.append(normalized.index[pos])
            values[pos] = result
        normalized = normalized.set_geometry(
            gpd.GeoSeries(values, index=normalized.index, name=normalized.geometry.name, crs=normalized.crs)
        )
    elif not repair_invalid:
        unrepairable = normalized.index[invalid_positions].tolist()
    geometries = normalized.geometry.array
    empty_indices = tuple(normalized.index[shapely.is_missing(geometries) | shapely.is_empty(geometries)])

    if id_field not in normalized.columns:
        normalized[id_field] = None

    id_values = ["" if pd.isna(value) else str(value).strip() for value in normalized[id_field]]
    occupied = set(id_values) - {""}
    generated = []
    collisions: Dict[str, List[int]] = {}
    for position, current in enumerate(id_values):
        if not current:
            properties = {field: normalized[field].iat[position] for field in attributes}
            base = stable_feature_id(normalized.geometry.iat[position], properties, prefix=id_prefix)
            collisions.setdefault(base, []).append(position)
            generated.append(normalized.index[position])
    for base, positions in collisions.items():
        # Break ties between colocated but distinguishable records independently
        # of input order. Truly identical records receive the same set of IDs.
        if len(positions) > 1:
            fields = normalized.columns.difference([id_field, normalized.geometry.name])
            positions.sort(key=lambda pos: json.dumps(
                [_json_value(normalized[field].iat[pos]) for field in fields],
                ensure_ascii=False, sort_keys=True,
            ))
        ordinal = 1
        for pos in positions:
            candidate = base if ordinal == 1 else "{}_{}".format(base, ordinal)
            while candidate in occupied:
                ordinal += 1
                candidate = "{}_{}".format(base, ordinal)
            id_values[pos] = candidate
            occupied.add(candidate)
            ordinal += 1
    normalized[id_field] = id_values

    report = NormalizationReport(
        source_crs=source_crs,
        target_crs=normalized.crs.to_string(),
        input_count=len(frame),
        output_count=len(normalized),
        repaired_geometry_indices=tuple(repaired),
        unrepairable_geometry_indices=tuple(unrepairable),
        empty_geometry_indices=empty_indices,
        generated_id_indices=tuple(generated),
        id_field=id_field,
    )
    return normalized, report
