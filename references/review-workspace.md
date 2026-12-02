# Map review

In either map template, open **Map settings** and turn on **Map review**. Click a feature or choose the selected feature, a layer, or an area in the review panel. Enter an opinion, choose a status and save it. Point, line and polygon marks are optional for features and layers. Areas need a mark. Use the checklist to filter, locate, edit or delete reviews. Turn off Map review to resume ordinary browsing. On narrow screens, collapse the panel to see more of the map.

Export reviews after changes and keep the downloaded `review.json` with the map. Browser storage is a convenience for the current browser and map, including on `file://`. It may disappear if you move the file or switch browsers. Share View retains its separate map-state and identity rules. It carries no review opinions.

## Reading a review file

| Fields | Meaning |
| --- | --- |
| `format`, `version`, `data_version`, `crs` | Review format identifier, schema version 1, map data fingerprint, and EPSG:4326 |
| `records[].id` | Persistent opinion ID |
| `target.type`, `layer_id`, `feature_id`, `stable_id` | Scope and identity. Always resolve a feature ID within its layer. |
| `target.label`, `anchor`, `layer_version` | Original label, representative position and layer fingerprint |
| `note`, `status`, `geometry` | The user's original text and status, plus a GeoJSON Point, LineString, Polygon or null |
| `data_version`, `created_at`, `updated_at`, `attachments` | Version reviewed, UTC timestamps and reserved attachment references |

Both anchors and marks use longitude, latitude order. A review mark records an opinion's location. Obtain separate authorization before using its geometry to edit a data source.

Title and presentation changes preserve the review fingerprint. When importing into a different data version, confirm that both files belong to the same project. For a changed layer, surviving stable IDs are candidates for recheck. Missing objects and uncertain identities stay in the checklist as unmatched. Unchanged layers retain their reviews. Area reviews need recheck when any layer's data changes. The original wording, status and location are available until a reviewer explicitly saves a new decision. Repeated imports keep the local copy of an opinion with the same ID and report conflicts.
