"""Render prepared geospatial layers as a self-contained Leaflet HTML page."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Union

from jinja2 import DictLoader, Environment, StrictUndefined, select_autoescape

from .locales import DEFAULT_LOCALE, load_catalog, merged_input_aliases, require_locale
from .resource_files import read_resource_text
from .spec import current_schema_version


PathLike = Union[str, Path]
_TEMPLATE_FILES = {
    "map-list": "map-list.html.j2",
    "multilayer": "multilayer.html.j2",
}


def _read_inline_asset(value: PathLike, label: str) -> str:
    """Accept either inline source text or a path to source text."""

    if isinstance(value, Path):
        if not value.is_file():
            raise FileNotFoundError(f"{label} asset does not exist: {value}")
        return value.read_text(encoding="utf-8")
    if not isinstance(value, str):
        raise TypeError(f"{label} must be source text or a filesystem path")
    if "\n" not in value and "\r" not in value:
        try:
            candidate = Path(value)
            if candidate.is_file():
                return candidate.read_text(encoding="utf-8")
        except OSError:
            # Long inline source can be an invalid Windows path; it is still valid source.
            pass
    return value


def _jsonable(value: Any) -> Any:
    """Convert common geospatial/scientific values to strict JSON values."""

    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        return [_jsonable(item) for item in sorted(value, key=str)]
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_jsonable(item) for item in value]

    geo_interface = getattr(value, "__geo_interface__", None)
    if geo_interface is not None:
        return _jsonable(geo_interface)

    item_method = getattr(value, "item", None)
    if callable(item_method):
        try:
            item = item_method()
        except (TypeError, ValueError):
            item = value
        if item is not value:
            return _jsonable(item)

    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        try:
            return isoformat()
        except (TypeError, ValueError):
            pass

    raise TypeError(f"Value of type {type(value).__name__} is not JSON serializable")


def _get_layer_value(layer: Any, key: str, default: Any = None) -> Any:
    if isinstance(layer, Mapping):
        return layer.get(key, default)
    return getattr(layer, key, default)


def _coerce_layers(prepared_layers: Any) -> List[Dict[str, Any]]:
    if isinstance(prepared_layers, Mapping):
        if "feature_collection" in prepared_layers:
            raw_layers: Iterable[Any] = [prepared_layers]
        else:
            raw_layers = prepared_layers.values()
    else:
        raw_layers = prepared_layers

    normalized: List[Dict[str, Any]] = []
    for index, raw_layer in enumerate(raw_layers):
        layer_spec = _get_layer_value(raw_layer, "spec", {})
        feature_collection = _get_layer_value(raw_layer, "feature_collection")
        if feature_collection is None:
            raise ValueError(f"Prepared layer {index + 1} has no feature_collection")
        if not isinstance(feature_collection, Mapping):
            feature_collection = _jsonable(feature_collection)
        if not isinstance(feature_collection, Mapping):
            raise TypeError(f"Prepared layer {index + 1} feature_collection must be an object")
        features = feature_collection.get("features")
        if not isinstance(features, list):
            raise ValueError(
                f"Prepared layer {index + 1} feature_collection must contain a features array"
            )
        records = _get_layer_value(raw_layer, "records")
        count = _get_layer_value(raw_layer, "count", len(features))
        normalized.append(
            {
                "spec": _jsonable(layer_spec or {}),
                "feature_collection": feature_collection,
                # Source callers may provide separate records with additional list attributes.
                **({"records": _jsonable(records)} if records is not None and
                   records != [f.get("properties", {}) for f in features] else {}),
                "count": int(count),
                "bounds": _jsonable(_get_layer_value(raw_layer, "bounds")),
                "visual": _jsonable(_get_layer_value(raw_layer, "visual", {})),
            }
        )
    if not normalized:
        raise ValueError("At least one prepared layer is required")
    return normalized


def _template_name(spec: Mapping[str, Any]) -> str:
    name = str(spec.get("template") or "").strip().lower()
    if name not in _TEMPLATE_FILES:
        supported = ", ".join(sorted(_TEMPLATE_FILES))
        raise ValueError(f"Unsupported HTML template {name!r}; choose one of: {supported}")
    return name


def _layer_keys(layer_spec: Mapping[str, Any]) -> set:
    return {str(layer_spec["id"])} if layer_spec.get("id") not in (None, "") else set()


def _validate_required_layers(
    template_name: str,
    spec: Mapping[str, Any],
    layers: List[Dict[str, Any]],
) -> None:
    if template_name != "multilayer":
        return
    declared = spec.get("layers")
    if not isinstance(declared, list):
        return
    prepared_keys = set()
    for layer in layers:
        layer_spec = layer.get("spec")
        if isinstance(layer_spec, Mapping):
            prepared_keys.update(_layer_keys(layer_spec))
    for index, declared_layer in enumerate(declared):
        if not isinstance(declared_layer, Mapping) or not declared_layer.get("required"):
            continue
        required_keys = _layer_keys(declared_layer)
        if required_keys and prepared_keys.isdisjoint(required_keys):
            expected = sorted(required_keys)[0]
            raise ValueError(f"Required multilayer input is missing: {expected}")
        if not required_keys and index >= len(layers):
            raise ValueError(f"Required multilayer input at position {index + 1} is missing")


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


def _script_text(serialized: str) -> str:
    return (
        serialized.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _safe_json_script(value: Any) -> str:
    return _script_text(_compact_json(_jsonable(value)))


def _encoded_object(fields: Dict[str, str]) -> str:
    """Assemble already-encoded JSON values in the same canonical order as sort_keys."""
    return "{" + ",".join(_compact_json(key) + ":" + fields[key] for key in sorted(fields)) + "}"


def _safe_script_source(source: str) -> str:
    return re.sub(r"</script", r"<\/script", source, flags=re.IGNORECASE)


def _safe_style_source(source: str) -> str:
    return re.sub(r"</style", r"<\/style", source, flags=re.IGNORECASE)


def _language(spec: Mapping[str, Any]) -> str:
    return require_locale(spec.get("locale", DEFAULT_LOCALE))


def _template_assets(template_name: str) -> Dict[str, str]:
    """Return shared assets plus narrowly scoped template enhancements."""

    javascript = read_resource_text("templates", "shared.js")
    javascript += "\n" + read_resource_text("templates", "saved-views.js")
    javascript += "\n" + read_resource_text("templates", "view-state.js")
    javascript += "\n" + read_resource_text("templates", "extensions.js")
    javascript += "\n" + read_resource_text("templates", "review-audio.js")
    javascript += "\n" + read_resource_text("templates", "review-package.js")
    javascript += "\n" + read_resource_text("templates", "review.js")
    javascript += "\n" + read_resource_text("templates", "overview.js")
    css = read_resource_text("templates", "atlas-studio-light.css")
    css += "\n" + read_resource_text("templates", "saved-views.css")
    css += "\n" + read_resource_text("templates", "view-state.css")
    css += "\n" + read_resource_text("templates", "review.css")
    if template_name == "multilayer":
        javascript += "\n" + read_resource_text(
            "templates", "multilayer-enhancements.js"
        )
        css += "\n" + read_resource_text(
            "templates", "multilayer-enhancements.css"
        )
    return {"javascript": javascript, "css": css}


def render_html(
    spec: Mapping[str, Any],
    prepared_layers: Any,
    out_path: PathLike,
    leaflet_js: PathLike,
    leaflet_css: PathLike,
    *,
    review_sources: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Render one of the bundled Leaflet templates to a single UTF-8 HTML file.

    ``prepared_layers`` may be a sequence or a name-to-layer mapping. Each layer
    must expose ``spec``, ``feature_collection``, ``count``, and
    ``bounds`` either as mapping keys or attributes.
    """

    if not isinstance(spec, Mapping):
        raise TypeError("spec must be a mapping")
    selected_template = _template_name(spec)
    locale = _language(spec)
    catalog = load_catalog(locale)
    layers = _coerce_layers(prepared_layers)
    _validate_required_layers(selected_template, spec, layers)

    template_sources = {
        name: read_resource_text("templates", name)
        for name in set(_TEMPLATE_FILES.values())
    }
    environment = Environment(
        loader=DictLoader(template_sources),
        autoescape=select_autoescape(("html", "j2")),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
    )
    template = environment.get_template(_TEMPLATE_FILES[selected_template])
    catalog_keys = ("locale", "shared", "view_state", "saved_views", selected_template.replace("-", "_"))
    envelope = {
        "version": str(spec.get("schema_version") or current_schema_version()),
        "template": selected_template,
        "spec": _jsonable(spec),
        "catalog": {key: catalog[key] for key in catalog_keys},
    }
    if selected_template == "map-list":
        aliases = merged_input_aliases()
        envelope["code_tokens"] = aliases["id_tokens"] + aliases["code_tokens"]
    # Serialize each feature collection once for both its measured size and its HTML payload.
    layer_json = []
    layer_sizes = {}
    review_layers = {}
    for index, layer in enumerate(layers):
        try:
            collection = _compact_json(layer["feature_collection"])
        except (TypeError, ValueError):
            # External prepared layers may contain datetimes, NumPy scalars or missing values.
            collection = _compact_json(_jsonable(layer["feature_collection"]))
        identifier = layer["spec"].get("id", f"layer-{index + 1}")
        layer_sizes[identifier] = len(collection.encode("utf-8"))
        review_source = (review_sources or {}).get(identifier, {})
        # Direct render callers without source provenance can only match identical data.
        identity = [identifier, review_source.get("source"), review_source.get("crs"),
                    review_source.get("id_field")] if review_source else [identifier, collection]
        if review_source.get("generated_id_attribute"):
            identity.append(review_source["generated_id_attribute"])
        review_layers[identifier] = {
            "version": hashlib.sha256(_compact_json(identity).encode("utf-8")).hexdigest(),
            "preserves_source_ids": review_source.get("preserves_source_ids", False),
            "generated_ids": review_source.get("generated_ids", []),
        }
        encoded = {k: _compact_json(v) for k, v in layer.items() if k != "feature_collection"}
        encoded["feature_collection"] = collection
        layer_json.append(_encoded_object(encoded))
    fields = {key: _compact_json(value) for key, value in envelope.items()}
    fields["layers"] = "[" + ",".join(layer_json) + "]"
    body = _script_text(_encoded_object(fields))
    key = hashlib.sha256(body.encode("utf-8")).hexdigest()
    payload_json = body[:-1] + ',"view_state_key":' + _compact_json(key) + '}'
    review_version = hashlib.sha256(_compact_json({
        layer: info["version"] for layer, info in review_layers.items()
    }).encode("utf-8")).hexdigest()
    assets = _template_assets(selected_template)
    vector = any(item.get("kind") == "vector" for item in spec.get("basemaps", []))
    basemap_js = read_resource_text("templates", "basemap-layer.js")
    basemap_css = ""
    if vector:
        basemap_js = (
            "/*\n" + read_resource_text("vendor", "maplibre-gl-5.6.2", "LICENSE.txt").replace("*/", "* /") + "\n*/\n" +
            "/*\n" + read_resource_text("vendor", "maplibre-gl-leaflet-0.1.4", "LICENSE").replace("*/", "* /") + "\n*/\n" +
            read_resource_text("vendor", "maplibre-gl-5.6.2", "maplibre-gl.js") + "\n" +
            read_resource_text("vendor", "maplibre-gl-leaflet-0.1.4", "leaflet-maplibre-gl.js") + "\n" + basemap_js
        )
        basemap_css = read_resource_text("vendor", "maplibre-gl-5.6.2", "maplibre-gl.css")
    rendered = template.render(
        basemap_js=_safe_script_source(basemap_js),
        basemap_css=_safe_style_source(basemap_css),
        language=locale,
        catalog=catalog,
        page_title=str(spec.get("title") or "Interactive map"),
        payload_json=payload_json,
        review_json=_safe_json_script({"data_version": review_version, "layers": review_layers}),
        leaflet_js=_safe_script_source(_read_inline_asset(leaflet_js, "Leaflet JavaScript")),
        leaflet_css=_safe_style_source(_read_inline_asset(leaflet_css, "Leaflet CSS")),
        shared_js=_safe_script_source(assets["javascript"]),
        shared_css=_safe_style_source(
            read_resource_text("templates", "shared.css")
        ),
        theme_css=_safe_style_source(assets["css"]),
    )

    destination = Path(out_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="\n") as output:
        output.write(rendered)
    layer_counts = {}
    for index, layer in enumerate(layers):
        layer_spec = layer.get("spec", {})
        identifier = layer_spec.get("id") or f"layer-{index + 1}"
        layer_counts[str(identifier)] = int(layer["count"])
    return {
        "path": destination.name,
        "template": selected_template,
        "single_file": True,
        "leaflet_embedded": True,
        "vector_renderer_embedded": vector,
        "basemap_live_check": "not_performed",
        "qa_interface": "__interactiveMapBuilderQA",
        "feature_count": sum(layer_counts.values()),
        "layer_counts": layer_counts,
        "layer_geojson_bytes": layer_sizes,
    }


__all__ = ["render_html"]
