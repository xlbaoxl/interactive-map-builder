# Opinion book

Open **Map settings** and enable **Opinion book**. Write an observation or record audio, then save. The view at the time of saving follows the new opinion. Choose **Link features** to add features by clicking the map or feature list. You can also pick a layer or draw points, lines and areas. Links and marks are optional and remain part of the same opinion.

**Revisit** restores the saved view. The detail section shows linked features and the original status of imported older reviews. For data revisions, surviving stable IDs are review candidates, missing IDs keep their old positions, and a saved view can still restore its camera. Use search to find an opinion by text or linked feature. Edit or delete individual entries.

For **Record audio**, allow the browser to use the microphone. Keep using the map during recording. The view timeline captures the starting view and settled changes. Use **Mark current view** to add a point in the timeline. Stop recording to play back the file or save it as an opinion. An optional local audio import is available under **Handoff**. Review and export audio while the local map is still open if the browser reports a storage problem.

Use **Handoff** to export a JSON backup for text opinions or a ZIP containing `review.json` and separate audio files. Copy the backup with the map and use the same menu to import into a fresh session or a revised map. Local storage and IndexedDB are browser conveniences. The exported files are the portable copies.

**Overview map** is a separate setting. It shows a stable data extent with an outline of the main map's current view. It can be collapsed or switched off independently.

## Reading an opinion file

| Fields | Meaning |
| --- | --- |
| `format`, `version`, `data_version`, `crs` | Opinion file identifier, schema version 2, map data fingerprint, and EPSG:4326 |
| `records[].id`, `note`, `created_at`, `updated_at` | Persistent opinion ID, original text and UTC timestamps |
| `references[]` | Optional features or layers. Resolve a feature ID within its layer. The original anchors, labels and layer fingerprints stay with the file. |
| `annotations[]` | Independent GeoJSON points, lines or polygons, in longitude and latitude order |
| `view` | Versioned map state plus a geographic viewport. Includes camera, visible layers, current focus, and recorded search and filter values. |
| `attachments[]` | Audio package filename, MIME, byte size, optional duration, and timed view snapshots in seconds |
| `legacy` | Imported version 1 target, status and attachment references |

Version 1 opinions carry forward their original text, geometry, time and anchor. A missing view remains `null`. Title or style changes preserve the review data identity. Cross-version import asks whether both files belong to the same project and retains old coordinates. Repeated imports retain the local record for IDs with conflicting content.

Map marks record discussion locations. Obtain separate authorization before using them to edit a data source. Share View remains a separate format for map state, with its own map identity checks.
