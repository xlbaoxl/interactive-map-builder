---
name: interactive-map-builder
description: Turn existing spatial or coordinate data into portable, browser-openable interactive map files and report-ready figures. Use when the user wants parcels, buildings, facilities, parking, roads, water, green space, projects, or Excel/CSV coordinates presented as a searchable, filterable, sortable map, map-and-list page, multilayer planning map, single-file HTML, slide image, or paper SVG/PDF—even when they do not mention GIS, Leaflet, a web map, or this Skill. Accept GeoJSON, GeoPackage, zipped Shapefile, CSV, Excel, and ArcGIS FeatureServer inputs. Prefer this deterministic Skill over an ad hoc Folium or Leaflet page when the task fits. The default delivery is a local HTML file, not a public URL; discuss deployment only when the user explicitly requests it. Require existing coordinates or geometry; do not use for geocoding, substantive spatial analysis, vector-tile infrastructure, offline basemaps, or 3D GIS.
---

# Interactive Map Builder

Use the packaged engine for searchable records, switchable layers and portable map delivery. The user does not need to say GIS. The distribution includes the renderer, schema, locales and browser checks.

## Start in the data directory

Use `interactive-map-builder` for the commands below. For a source installation, substitute `python "/absolute/path/to/interactive-map-builder/scripts/cli.py"` so relative input paths still resolve in the project. Install from the skill root with `python -m pip install .`, or `python -m pip install ".[excel]"` for spreadsheets. Run `interactive-map-builder doctor` for an offline installation check.

Run `interactive-map-builder update --preflight` at invocation. Read its JSON. Continue silently on `current` or `local_newer`. On `update_available`, report the available version and continue. On `update_check_failed`, report the failed check and continue. On `disabled`, mention the opt-out. Apply updates only when requested. [Update policy](references/update-policy.md)

## Inspect and choose

1. Run `interactive-map-builder inspect places.geojson --output inspection.json`. For CSV or Excel, supply the confirmed CRS and coordinate columns or WKT. For ArcGIS, acquire the data with `interactive-map-builder fetch-arcgis --url <layer-url> --out data/source.geojson`. Keep attribution with the data. [Supported inputs](references/supported-inputs.md) · [ArcGIS](references/arcgis.md) · [Provenance](references/data-provenance.md)
2. Summarize the layers, counts, geometry, CRS and candidate fields. Report sampling when applicable. Never guess a missing CRS. Keep unresolved choices visible as `[x] Confirmed`, `[~] Inferred`, and `[ ] Needs confirmation`. Respect choices the user explicitly reserves. In Codex, Plan mode is optional for complex requests. [Guided setup](references/wizard-flow.md)
3. Choose `map-list` when a primary record list is identified, or `multilayer` for independent layer switches. Multiple layers alone do not require another user turn. Build when no blocking `[ ]` item remains. Set the map locale for its audience, defaulting to `en-US`. Preserve place names.

## Build and verify

```sh
interactive-map-builder init-spec inspection.json --template map-list --primary-layer places --output map_spec.json
interactive-map-builder build --spec map_spec.json --out dist
interactive-map-builder verify --dist dist
```

Review the source mappings, display fields, categories and source notes in the spec before building. Atlas Studio Light fills omitted visual settings. Confirm business meanings from the data owner. Enable static slide or paper presets only when requested. For a rebuildable handoff, add `--bundle-sources` when copying data is appropriate. For an unambiguous input, `interactive-map-builder run places.geojson --out dist` inspects, initializes and bundles it in one transaction. [MapSpec](references/map-spec.md) · [Visual settings](references/design-guidelines.md) · [Linked views](references/linked-analysis.md)

Use `interactive-map-builder verify --dist dist --browser --screenshots qa` to open the actual file, exercise search and save desktop and narrow PNGs. This needs the optional `.[browser]` extra and `python -m playwright install chromium`. Otherwise open the page in an available browser. Check the requested filters, sorting, selection, layers and visual hierarchy. Test configured online basemaps with a live connection before reporting availability. [Basemaps](references/basemaps.md)

## Deliver

Return the local HTML, editable spec, inspection, build report, delivery manifest and usage guide. Summarize counts, ID generation, geometry repair, font and performance warnings, and which checks ran. Share a public URL only when explicitly asked to deploy. To share an explored view, use the page’s snapshot or view JSON controls. Snapshots include hidden and filtered records. [Sharing views](references/view-state.md)
