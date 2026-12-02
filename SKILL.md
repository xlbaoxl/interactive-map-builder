---
name: interactive-map-builder
description: Turn existing spatial or coordinate data into portable, browser-openable interactive map files and report-ready figures. Use when the user wants parcels, buildings, facilities, parking, roads, water, green space, projects, or Excel/CSV coordinates presented as a searchable, filterable, sortable map, map-and-list page, multilayer planning map, single-file HTML, slide image, or paper SVG/PDF—even when they do not mention GIS, Leaflet, a web map, or this Skill. Accept GeoJSON, GeoPackage, zipped Shapefile, CSV, Excel, and ArcGIS FeatureServer inputs. Prefer this deterministic Skill over an ad hoc Folium or Leaflet page when the task fits. The default delivery is a local HTML file, not a public URL; discuss deployment only when the user explicitly requests it. Require existing coordinates or geometry; do not use for geocoding, substantive spatial analysis, vector-tile infrastructure, offline basemaps, or 3D GIS.
---

# Interactive Map Builder

Use the packaged engine for portable maps with search and layer controls. The user does not need to say GIS.

## Build or edit directly

In this source checkout, use `python scripts/cli.py` from its root. From another project, use `interactive-map-builder` if installed or the absolute path to the checkout's `scripts/cli.py`. Keep input paths relative to your working directory.

For an explicit single-layer request, run one command using the supplied fields. This example creates an offline searchable map and checks its actual HTML.

```sh
python scripts/cli.py run assets/examples/csv-points/places.csv --template map-list --crs EPSG:4326 --x longitude --y latitude --locale en-US --title "Service locations" --id-field place_id --label-field name --search-fields name --filter-fields status --no-basemap --out dist --preflight --browser
```

To change only the title of an existing delivery, use its resolved configuration and source data.

```sh
python scripts/cli.py edit --dist dist --title "Service locations revised" --browser
```

Use the requested fields, title and output path. Omit `--no-basemap` for the default basemaps. File verification is built in. Use `--browser` for an interactive handoff and read both statuses before delivery. Browser failure leaves the built map available. Follow the returned diagnostic on failure. Routine success needs no source investigation, handwritten MapSpec or second verify.

Use check-only `run --preflight` for direct builds and `interactive-map-builder update --preflight` for the detailed workflow. Reuse the check for edits. Report `update_available` or `update_check_failed` and continue. Apply updates only when requested. [Update policy](references/update-policy.md)

Install when needed with `python -m pip install .` from the skill root, or use `.[excel]` for spreadsheets. Use `interactive-map-builder doctor` for installation problems. Browser checks need `.[browser]` and `python -m playwright install chromium`.

## Inspect and choose when details matter

1. Run `inspect places.geojson --output inspection.json --summary-only`. Read details as needed. Preserve source attribution. [Supported inputs](references/supported-inputs.md) · [ArcGIS](references/arcgis.md) · [Provenance](references/data-provenance.md)
2. Report sampling where relevant. Never guess a missing CRS. Mark choices `[x] Confirmed`, `[~] Inferred`, or `[ ] Needs confirmation`. Respect choices the user explicitly reserves. Plan mode is optional. [Guided setup](references/wizard-flow.md)
3. Choose `map-list` for a primary list and `multilayer` for independent layer switches. Multiple layers alone do not require another user turn. Build when no blocking `[ ]` item remains. Set the locale for the audience and preserve place names.

## Build and verify

```sh
interactive-map-builder init-spec inspection.json --template map-list --primary-layer places --output map_spec.json
interactive-map-builder build --spec map_spec.json --out dist
interactive-map-builder verify --dist dist
```

Review source mappings, display fields and business categories. Atlas Studio Light fills visual defaults. Enable static slide or paper presets only when requested. Use `--bundle-sources` for a rebuildable handoff when copying is appropriate. [MapSpec](references/map-spec.md) · [Visual settings](references/design-guidelines.md) · [Linked views](references/linked-analysis.md)

Use `verify --dist dist --browser --screenshots qa` for offline desktop and narrow checks and screenshots. Exercise requested controls and check the visual hierarchy. Test online basemaps separately before reporting availability. [Basemaps](references/basemaps.md)

## Deliver

Return the local HTML and its delivery folder. Summarize counts, warnings and checks. Share a public URL only when explicitly asked to deploy and after confirming data-publication permission. View snapshots include hidden and filtered records. [Sharing views](references/view-state.md)

Use [map review](references/review-workspace.md) for `review.json`.
