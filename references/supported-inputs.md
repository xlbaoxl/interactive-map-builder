# Supported inputs

| Format | Required mapping | Notes |
|---|---|---|
| GeoJSON | CRS unless the file follows RFC 7946 | Treated as EPSG:4326 only when RFC 7946 semantics are explicit. |
| GeoPackage | Layer name when more than one layer exists | Preserve the stored CRS. |
| Shapefile ZIP | Use `--layer folder/places.shp` or `source.layer` when more than one exists | A unique filename or stem also works. Archive member names appear in selection errors. |
| CSV | `lonlat` fields or WKT field, plus CRS | Coordinates alone are not geocoded. |
| Excel | Sheet plus `lonlat` fields or WKT field, plus CRS | Read values only; formulas are not evaluated. |

Declare tabular geometry under `source.geometry`:

```json
{"type": "lonlat", "x_field": "longitude", "y_field": "latitude"}
```

or:

```json
{"type": "wkt", "wkt_field": "geometry_wkt"}
```

Omit encoding for Shapefile ZIP so GDAL and `.cpg` metadata can decide. CSV defaults to
UTF-8 with BOM support; use `--encoding` only for a legacy encoding. Treat missing CRS,
empty data, non-finite coordinates, unsupported geometry, or absent configured fields as
blocking errors.

The inspector recognizes the exact coordinate and geometry aliases declared by the packaged
locale catalogs. It reports all plausible candidates. `init-spec` uses them only when one
unambiguous geometry mapping and an explicit CRS are available.

The builder validates every normalized longitude and latitude against the EPSG:4326 ranges
of ±180° and ±90°. Check the order of the coordinate columns and the declared source CRS
if validation reports out-of-range coordinates. Invalid CSV and spreadsheet coordinate
values are reported by table row, counting the header as row 1. An explicit CSV or
Shapefile encoding follows the source into the generated spec.
CSV identifiers such as postal codes and parcel IDs retain leading zeros.

CSV, Excel and GeoPackage profiles inspect at most 20,000 rows per layer. The report
includes the total feature count and identifies sample-based field summaries with
`sampled_feature_count`. For a sampled spatial layer, `sample_vertex_count` covers
only the sample. The builder checks all rows. Automatic ID selection requires complete,
unique, nonblank values across the entire layer. Sampled data and layers without a
verified ID receive generated IDs. A sampled profile leaves category colors editable
without guessing all category values.

When the inspection report recommends simplification, set `simplify` to `light` or
`medium` after explaining that only the interactive geometry copy changes.
